#!/usr/bin/env python
# :coding: utf-8
# :copyright: Copyright (c) 2025 bigyellow

import json
import logging
import os
import shutil
import tempfile
import threading
import zipfile

from ftrack_action_handler.action import BaseAction
import ftrack_api

VIDEO_EXTENSIONS = (
    '.mov', '.mp4', '.avi', '.mxf', '.mkv', '.webm', '.m4v',
)

UNWANTED_COMPONENTS = [
    'ftrackreview-image',
    'ftrackreview-image-high',
    'thumbnail',
    'ftrackreview-mp4',
    'ftrackreview-mp4-1080',
    'ftrackreview-mp4-1440',
    'ftrackreview-mp4-2160',
]


class SyncComponents(BaseAction):
    '''Copy components uploaded to ftrack.server onto the session location.'''

    label = 'Sync components from cloud to local'
    identifier = 'com.ftrack.recipes.sync_components'
    description = 'Copy components from ftrack.server onto the current local location'
    icon = 'https://pipedream.com/s.v0/app_1P6hQ8/logo/96'

    def discover(self, session, entities, event):

        if not entities:
            return False

        if len(entities) == 1 and entities[0][0] == 'List':
            my_list = session.get(*entities[0])
            return (
                my_list['system_type'] == 'assetversion' and bool(my_list['items'])
            )

        return all(
            entity_type == 'AssetVersion' or self._is_component_type(entity_type)
            for entity_type, _ in entities
        )

    def _is_component_type(self, entity_type):
        return entity_type == 'Component' or entity_type.endswith('Component')

    def _iter_components(self, session, entities):
        '''Return selected components, or every component on selected versions.'''
        seen = set()
        components = []

        def add(component):
            if component is None or component['id'] in seen:
                return
            seen.add(component['id'])
            components.append(component)

        if len(entities) == 1 and entities[0][0] == 'List':
            for version in session.get(*entities[0])['items']:
                for component in version['components']:
                    add(component)
            return components

        for entity_type, entity_id in entities:
            if entity_type == 'AssetVersion':
                version = session.get(entity_type, entity_id)
                for component in version['components']:
                    add(component)
            elif self._is_component_type(entity_type):
                add(session.get(entity_type, entity_id))

        return components

    def _destination_location(self, session):
        '''Return the custom location configured on *session*.

        Locations with an accessor are sorted by priority. A storage-scenario
        location and the site named by ``FTRACK_LOCATION`` are both registered
        at priority 1, ahead of the built-in locations.
        '''
        candidates = [
            location
            for location in session.query('Location').all()
            if location.accessor and not location['name'].startswith('ftrack.')
        ]
        if not candidates:
            return None

        return sorted(candidates, key=lambda location: location.priority)[0]

    def _configure_destination(self, session, location_name, prefix):
        '''Return the destination location, copying disk setup when needed.

        A worker session does not inherit in-memory accessor state. If the
        location plugin did not run for this session, rebuild it from the
        prefix captured on the action session.
        '''
        location = self._destination_location(session)
        if location is not None:
            return location

        if not location_name or not prefix:
            return None

        location = session.query(
            'Location where name is "{0}"'.format(location_name)
        ).one()
        location.accessor = ftrack_api.accessor.disk.DiskAccessor(prefix=prefix)
        location.structure = ftrack_api.structure.standard.StandardStructure()
        location.priority = 1
        return location

    def _normalize_file_type(self, component):
        '''Give *component* a leading dot on ``file_type`` when it is missing.

        Files dragged onto the web are often stored as ``jpg`` rather than
        ``.jpg``. ``StandardStructure`` joins name and file type directly, so
        the NAS file would be ``thumbnailjpg``.
        '''
        file_type = component['file_type']
        if not file_type or file_type is ftrack_api.symbol.NOT_SET:
            return

        file_type = str(file_type)
        if not file_type.startswith('.'):
            component['file_type'] = '.' + file_type

        if component.entity_type in ('SequenceComponent', 'ContainerComponent'):
            for member in component['members']:
                self._normalize_file_type(member)

    def _label(self, component):
        file_type = component['file_type'] or ''
        file_type = str(file_type)
        if file_type and not file_type.startswith('.'):
            file_type = '.' + file_type
        return '{0}{1}'.format(component['name'], file_type)

    def _flag(self, event, name, default):
        value = event['data'].get('values', {}).get(name, default)
        if isinstance(value, str):
            return value.lower() == 'true'
        return bool(value)

    def _server_link(self, session, component_id, location_id):
        links = session.query(
            'ComponentLocation where component_id is "{0}" and location_id is "{1}"'
            .format(component_id, location_id)
        ).all()
        return links[0] if links else None

    def _server_url(self, session, component):
        return '{0}/component/get?id={1}'.format(
            session.server_url.rstrip('/'), component['id']
        )

    def _keep_server_location(self, session, component, server_location, resource_identifier):
        '''Make sure the ftrack.server link still exists after the copy.

        ``add_component`` registers the destination. It does not remove the
        source. If that link is missing afterwards, put it back so the
        component panel still shows the original URL row.
        '''
        if self._server_link(session, component['id'], server_location['id']):
            return

        session.create(
            'ComponentLocation',
            {
                'component_id': component['id'],
                'location_id': server_location['id'],
                'resource_identifier': resource_identifier or component['id'],
            },
        )
        session.commit()

    def _set_job(self, session, job, status, description):
        job['status'] = status
        job['data'] = json.dumps({'description': description})
        session.commit()

    def _format_report(self, destination_name, results, errors, skipped_review):
        lines = [
            'Saved {0} file(s) to {1}'.format(len(results), destination_name)
        ]
        for item in results:
            lines.append('')
            lines.append(item['label'])
            lines.append(item['path'])
            if item.get('note'):
                lines.append(item['note'])
            elif item.get('server_url'):
                lines.append('ftrack.server: {0}'.format(item['server_url']))
            elif item.get('removed_from_server'):
                lines.append('ftrack.server: removed')

        if skipped_review:
            lines.append('')
            lines.append(
                'Skipped {0} review proxy or thumbnail component(s).'.format(
                    skipped_review
                )
            )
        if errors:
            lines.append('')
            lines.append('Failed:')
            lines.extend(errors)
        return '\n'.join(lines)

    def _is_zip(self, component):
        file_type = str(component['file_type'] or '').lower().lstrip('.')
        name = str(component['name'] or '').lower()
        return file_type == 'zip' or name.endswith('.zip')

    def _component_key(self, name, file_type):
        file_type = str(file_type or '').lower()
        if file_type and not file_type.startswith('.'):
            file_type = '.' + file_type
        return (name, file_type)

    def _download_to(self, server_location, component, path):
        resource_identifier = server_location.get_resource_identifier(component)
        source = server_location.accessor.open(resource_identifier, 'rb')
        try:
            with open(path, 'wb') as target:
                chunk = source.read(ftrack_api.symbol.CHUNK_SIZE)
                while chunk:
                    target.write(chunk)
                    chunk = source.read(ftrack_api.symbol.CHUNK_SIZE)
        finally:
            source.close()

    def _extract_zip(self, zip_path, target_dir):
        root = os.path.realpath(target_dir)
        with zipfile.ZipFile(zip_path) as archive:
            for info in archive.infolist():
                destination = os.path.realpath(
                    os.path.join(target_dir, info.filename)
                )
                if destination != root and not destination.startswith(root + os.sep):
                    raise ValueError(
                        'Refusing to extract {0}'.format(info.filename)
                    )
            archive.extractall(target_dir)

    def _iter_zip_files(self, root):
        root_real = os.path.realpath(root)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [
                name for name in dirnames
                if name != '__MACOSX' and not name.startswith('.')
            ]
            for filename in filenames:
                if filename.startswith('.') or filename.startswith('._'):
                    continue
                path = os.path.join(dirpath, filename)
                if not os.path.isfile(path):
                    continue
                if not os.path.realpath(path).startswith(root_real + os.sep):
                    continue
                yield path

    def _has_review_proxy(self, version):
        for component in version['components']:
            if str(component['name'] or '').startswith('ftrackreview-mp4'):
                return True
        return False

    def _remove_zip_component(self, session, component, server_location, destination):
        '''Drop the transport zip once its contents are published.'''
        for location in (server_location, destination):
            try:
                if location.get_component_availability(component) > 0:
                    location.remove_component(component)
            except Exception:
                self.logger.exception(
                    'Failed to remove zip from %s', location['name']
                )
        session.delete(component)
        session.commit()

    def _publish_zip(
        self, session, job, component, destination, server_location, index, total
    ):
        '''Unpack a zip and publish each file onto the same asset version.'''
        label = self._label(component)
        version = component['version']
        results = []
        errors = []
        temp_dir = tempfile.mkdtemp(prefix='ftrack-sync-')

        try:
            self._set_job(
                session,
                job,
                'running',
                'Unpacking {0}/{1}: {2}'.format(index, total, label),
            )
            zip_path = os.path.join(temp_dir, 'package.zip')
            extract_dir = os.path.join(temp_dir, 'contents')
            os.makedirs(extract_dir)
            self._download_to(server_location, component, zip_path)
            self._extract_zip(zip_path, extract_dir)
            files = list(self._iter_zip_files(extract_dir))
            if not files:
                errors.append('{0}: zip archive is empty'.format(label))
                return results, errors

            existing = set(
                self._component_key(current['name'], current['file_type'])
                for current in version['components']
            )

            for file_index, path in enumerate(files, start=1):
                stem, extension = os.path.splitext(os.path.basename(path))
                file_label = stem + extension
                self._set_job(
                    session,
                    job,
                    'running',
                    'Publishing {0}/{1} from {2}: {3}'.format(
                        file_index, len(files), label, file_label
                    ),
                )
                key = self._component_key(stem, extension)
                if key in existing:
                    if (
                        extension.lower() in VIDEO_EXTENSIONS
                        and not self._has_review_proxy(version)
                    ):
                        note = self._encode_video(
                            session, job, version, path, file_label, errors
                        )
                        results.append({
                            'label': file_label,
                            'path': 'Already on this version',
                            'note': note,
                        })
                    continue

                try:
                    created = version.create_component(
                        path,
                        data={'name': stem},
                        location=destination,
                    )
                except Exception as error:
                    self.logger.exception('Failed to publish %s', file_label)
                    errors.append('{0}: {1}'.format(file_label, error))
                    continue

                existing.add(self._component_key(
                    created['name'], created['file_type']
                ))
                try:
                    saved_path = destination.get_filesystem_path(created)
                except Exception:
                    saved_path = file_label

                note = None
                if extension.lower() in VIDEO_EXTENSIONS:
                    note = self._encode_video(
                        session, job, version, path, file_label, errors
                    )
                results.append({
                    'label': file_label,
                    'path': saved_path,
                    'note': note,
                })

            if not errors:
                self._remove_zip_component(
                    session, component, server_location, destination
                )
            return results, errors

        finally:
            shutil.rmtree(temp_dir, ignore_errors=True)

    def _encode_video(self, session, job, version, path, file_label, errors):
        '''Start an ftrack encode job and keep the NAS copy of the original.'''
        self._set_job(
            session,
            job,
            'running',
            'Encoding {0}'.format(file_label),
        )
        try:
            # keep_original=False drops the temporary server upload used for
            # encoding. The file already published to the NAS stays put.
            version.encode_media(path, keep_original=False)
        except Exception as error:
            self.logger.exception('Failed to encode %s', file_label)
            errors.append('encode {0}: {1}'.format(file_label, error))
            return 'Encoding failed: {0}'.format(error)
        return 'Encoding started. Review proxy will appear on this version.'

    def _sync(self, job_id, entities, skip_review, remove_source, location_name, prefix):
        '''Copy components on a private session so the web UI is not blocked.'''
        session = ftrack_api.Session(auto_connect_event_hub=False)
        job = session.get('Job', job_id)

        try:
            destination = self._configure_destination(session, location_name, prefix)
            if destination is None:
                self._set_job(
                    session,
                    job,
                    'failed',
                    'No custom location is configured for this session.',
                )
                return

            server_location = session.query(
                'Location where name is "ftrack.server"'
            ).one()

            pending = []
            skipped_review = 0
            for component in self._iter_components(session, entities):
                if skip_review and component['name'] in UNWANTED_COMPONENTS:
                    skipped_review += 1
                    continue
                if server_location.get_component_availability(component) <= 0:
                    continue
                pending.append(component)

            total = len(pending)
            if not total:
                if skipped_review:
                    message = (
                        'Skipped review proxies and thumbnails. '
                        'Nothing else to sync from ftrack.server.'
                    )
                else:
                    message = 'Nothing to sync from ftrack.server.'
                self._set_job(session, job, 'done', message)
                return

            results = []
            errors = []

            for index, component in enumerate(pending, start=1):
                label = self._label(component)
                if self._is_zip(component):
                    try:
                        zip_results, zip_errors = self._publish_zip(
                            session,
                            job,
                            component,
                            destination,
                            server_location,
                            index,
                            total,
                        )
                    except Exception as error:
                        self.logger.exception('Failed to unpack %s', label)
                        errors.append('{0}: {1}'.format(label, error))
                    else:
                        results.extend(zip_results)
                        errors.extend(zip_errors)
                    continue

                self._set_job(
                    session,
                    job,
                    'running',
                    'Syncing {0}/{1}: {2}'.format(index, total, label),
                )

                try:
                    resource_identifier = server_location.get_resource_identifier(
                        component
                    )
                except ftrack_api.exception.ComponentNotInLocationError:
                    resource_identifier = component['id']

                copied = destination.get_component_availability(component) >= 100
                if not copied:
                    self._normalize_file_type(component)
                    try:
                        destination.add_component(component, server_location)
                    except ftrack_api.exception.ComponentInLocationError:
                        copied = True
                    except Exception as error:
                        self.logger.exception(
                            'Failed to sync %s to %s', label, destination['name']
                        )
                        errors.append('{0}: {1}'.format(label, error))
                        continue
                    else:
                        copied = True

                if not copied:
                    continue

                try:
                    path = destination.get_filesystem_path(component)
                except Exception:
                    path = label

                server_url = None
                if remove_source:
                    try:
                        server_location.remove_component(component)
                    except Exception as error:
                        self.logger.exception(
                            'Failed to remove %s from ftrack.server', label
                        )
                        errors.append('remove {0}: {1}'.format(label, error))
                        server_url = self._server_url(session, component)
                else:
                    try:
                        self._keep_server_location(
                            session,
                            component,
                            server_location,
                            resource_identifier,
                        )
                    except Exception as error:
                        self.logger.exception(
                            'Failed to keep %s on ftrack.server', label
                        )
                        errors.append('keep server copy {0}: {1}'.format(label, error))
                    server_url = self._server_url(session, component)

                results.append({
                    'label': label,
                    'path': path,
                    'server_url': server_url,
                    'removed_from_server': remove_source and not server_url,
                })

            report = self._format_report(
                destination['name'], results, errors, skipped_review
            )
            self._set_job(
                session,
                job,
                'failed' if errors and not results else 'done',
                report,
            )

        except Exception as error:
            self.logger.exception('Sync failed')
            try:
                session.rollback()
            except Exception:
                pass
            job = session.get('Job', job_id)
            self._set_job(session, job, 'failed', 'Sync failed: {0}'.format(error))
        finally:
            session.close()

    def interface(self, session, entities, event):
        '''Ask which components to copy and whether to delete the cloud copy.'''
        if 'values' in event['data']:
            return None

        if self._destination_location(session) is None:
            return None

        return [
            {
                'label': 'Skip review proxies and thumbnails',
                'type': 'boolean',
                'name': 'skip_review',
                'value': True,
            },
            {
                'label': 'Remove source files from ftrack.server',
                'type': 'boolean',
                'name': 'remove_source',
                'value': False,
            },
        ]

    def launch(self, session, entities, event):
        destination = self._destination_location(session)
        if destination is None:
            return {
                'success': False,
                'message': 'No custom location is configured for this session.',
            }

        user_id = event['source']['user']['id']
        job = session.create(
            'Job',
            {
                'user_id': user_id,
                'status': 'running',
                'data': json.dumps({'description': 'Preparing sync...'}),
            },
        )
        session.commit()

        prefix = getattr(destination.accessor, 'prefix', None)
        worker = threading.Thread(
            target=self._sync,
            args=(
                job['id'],
                list(entities),
                self._flag(event, 'skip_review', True),
                self._flag(event, 'remove_source', False),
                destination['name'],
                prefix,
            ),
        )
        worker.daemon = False
        worker.start()

        return {
            'success': True,
            'message': 'Sync started. Progress and the saved-file list are in Jobs.',
        }


def register(session, **kw):

    if not isinstance(session, ftrack_api.Session):
        return

    action = SyncComponents(session)
    action.register()


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    session = ftrack_api.Session(auto_connect_event_hub=True)
    register(session)
    logging.info('Registered actions and listening for event. Use Ctrl-C to abort.')
    session.event_hub.wait()
