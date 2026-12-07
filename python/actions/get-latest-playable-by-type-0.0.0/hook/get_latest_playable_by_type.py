#!/usr/bin/env python
# :coding: utf-8
# :copyright: Copyright (c) 2026 brotiger

import datetime
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time

from ftrack_action_handler.action import BaseAction
import ftrack_api


NON_CONTEXTS = {
    'Task',
    'Asset',
    'AssetVersion',
    'User',
    'Note',
    'ReviewSession',
    'List',
    'ProjectSchema',
    'Component',
    'FileComponent',
    'SequenceComponent',
    'ContainerComponent',
}

BATCH_SIZE = 80
SKIP_LIMIT = 30
_LANGUAGE_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'language.json'
)


def _load_strings():
    '''Return the string table selected by language.json. Default is Chinese.'''
    try:
        with open(_LANGUAGE_PATH, 'r') as handle:
            data = json.load(handle)
    except Exception:
        data = {}
    language = data.get('language') or 'zh'
    strings = data.get(language) or data.get('zh') or {}
    return strings


STRINGS = _load_strings()


def _t(key, *args):
    '''Return one user-facing string in the configured language.'''
    template = STRINGS.get(key, key)
    if args:
        return template.format(*args)
    return template


class GetLatestPlayableByType(BaseAction):
    '''Collect the latest playable version of one task type, in shot order.'''

    label = _t('label')
    identifier = 'com.ftrack.recipes.get_latest_playable_by_type'
    description = _t('description')
    icon = 'https://img.icons8.com/?size=160&id=dh6TMx3oXwJC&format=png'

    def discover(self, session, entities, event):
        contexts = self._contexts(session, entities)
        if not contexts:
            return False
        project_ids = set(self._project(context)['id'] for context in contexts)
        return len(project_ids) == 1

    def interface(self, session, entities, event):
        if event['data'].get('values', {}):
            return None

        contexts = self._contexts(session, entities)
        if not contexts:
            return None

        shots = self._shots(session, contexts)
        if not shots:
            return [{
                'type': 'label',
                'value': _t('no_shots'),
            }]

        options = self._task_type_options(session, shots)
        if not options:
            return [{
                'type': 'label',
                'value': _t('no_tasks'),
            }]

        return [
            {
                'label': _t('task_type'),
                'type': 'enumerator',
                'name': 'task_type_id',
                'value': options[0]['value'],
                'data': options,
            },
            {
                'label': _t('internal_list'),
                'type': 'boolean',
                'name': 'internal_list',
                'value': True,
            },
            {
                'label': _t('client_review'),
                'type': 'boolean',
                'name': 'client_review',
                'value': False,
            },
            {
                'type': 'label',
                'value': _t('help'),
            },
        ]

    def launch(self, session, entities, event):
        '''Return immediately. A separate process collects versions and builds the outputs.'''
        values = event['data'].get('values', {})
        context_keys, task_type_id, internal_list, client_review, error = (
            self._read_form(entities, values)
        )
        if error:
            return {'success': False, 'message': error}

        payload = {
            'user_id': event['source']['user']['id'],
            'context_keys': context_keys,
            'task_type_id': task_type_id,
            'internal_list': internal_list,
            'client_review': client_review,
        }
        handle, path = tempfile.mkstemp(prefix='get-latest-playable-by-type-', suffix='.json')
        os.close(handle)
        with open(path, 'w') as payload_file:
            json.dump(payload, payload_file)

        environment = os.environ.copy()
        environment['FTRACK_SERVER'] = session.server_url
        environment['FTRACK_API_USER'] = session.api_user
        environment['FTRACK_API_KEY'] = session.api_key
        environment['FTRACK_EVENT_PLUGIN_PATH'] = ''
        try:
            subprocess.Popen(
                [sys.executable, os.path.abspath(__file__), '--run-job', path],
                env=environment,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                close_fds=True,
            )
        except Exception as error:
            try:
                os.remove(path)
            except OSError:
                pass
            return {
                'success': False,
                'message': _t('start_failed', error),
            }

        return {
            'success': True,
            'message': _t('started'),
        }

    def _read_form(self, entities, values):
        if not entities:
            return None, None, None, None, (
                _t('select_context')
            )
        context_keys = []
        for entity_type, entity_id in entities:
            if entity_type in NON_CONTEXTS or str(entity_type).endswith('Component'):
                return None, None, None, None, (
                    _t('select_context')
                )
            context_keys.append([entity_type, entity_id])

        task_type_id = values.get('task_type_id')
        if not task_type_id:
            return None, None, None, None, _t('choose_task_type')

        internal_list = self._flag(values.get('internal_list'))
        client_review = self._flag(values.get('client_review'))
        if not internal_list and not client_review:
            return None, None, None, None, (
                _t('choose_output')
            )
        return context_keys, task_type_id, internal_list, client_review, None

    def _run(self, user_id, context_keys, task_type_id, internal_list, client_review):
        '''Create the Job, then the list and review, in this process.'''
        time.sleep(0.5)
        session = ftrack_api.Session(
            auto_connect_event_hub=False, plugin_paths=[]
        )
        job = None
        try:
            job = session.create(
                'Job',
                {
                    'user_id': user_id,
                    'status': 'running',
                    'data': json.dumps(
                        {'description': _t('collecting')}
                    ),
                },
            )
            session.commit()

            contexts = [
                session.get(entity_type, entity_id)
                for entity_type, entity_id in context_keys
            ]
            project_ids = set(self._project(context)['id'] for context in contexts)
            if len(project_ids) != 1:
                self._set_job(
                    session, job, 'failed',
                    _t('single_project'),
                )
                return

            shots = self._shots(session, contexts)
            if not shots:
                self._set_job(
                    session, job, 'failed',
                    _t('no_shots'),
                )
                return

            task_type = session.get('Type', task_type_id)
            if task_type is None:
                self._set_job(session, job, 'failed', _t('choose_task_type'))
                return

            playable, missing, no_mp4, shot_count, fallbacks = self._collect(
                session, shots, task_type_id
            )
            if not playable:
                self._set_job(
                    session, job, 'failed',
                    self._empty_message(
                        task_type['name'], shot_count, missing, no_mp4
                    ),
                )
                return

            project = self._project(shots[0])
            title = self._title(task_type['name'], contexts, shots)
            notes = self._skip_notes(missing, no_mp4)
            notes.extend(self._fallback_notes(fallbacks))
            created = []
            errors = []

            if internal_list:
                try:
                    created.append(self._create_list(
                        session, user_id, project, title, playable, notes
                    ))
                except Exception as error:
                    self.logger.exception('Failed to create the internal list')
                    errors.append(_t('internal_list_error', error))

            if client_review:
                try:
                    created.append(self._create_review(
                        session, project, title, playable, notes
                    ))
                except Exception as error:
                    self.logger.exception('Failed to create the client review')
                    errors.append(_t('client_review_error', error))

            if not created:
                session.rollback()
                self._set_job(
                    session, job, 'failed',
                    _t('nothing_created', '\n'.join(errors)),
                )
                return

            lines = [
                _t('summary', shot_count, len(playable))
            ]
            lines.extend(created)
            lines.extend(errors)
            lines.extend(notes)
            status = 'done' if not errors else 'failed'
            self._set_job(session, job, status, '\n'.join(lines))
        except Exception as error:
            self.logger.exception('Failed to collect latest versions')
            job_id = None
            try:
                job_id = job['id']
            except Exception:
                job_id = None
            try:
                session.rollback()
            except Exception:
                pass
            if job_id:
                try:
                    failed = session.get('Job', job_id)
                    self._set_job(
                        session,
                        failed,
                        'failed',
                        _t('failed', error),
                    )
                except Exception:
                    self.logger.exception(
                        'Could not mark the get-latest-playable-by-type job as failed'
                    )
        finally:
            session.close()

    def _collect(self, session, shots, task_type_id):
        '''Return playable versions, skipped shots, and fallback notes.

        Versions are grouped by task and asset. The newest published version
        is used when it has an mp4 on ftrack.server. Otherwise the closest
        older version of that same asset on that task is used.
        '''
        shot_ids = [shot['id'] for shot in shots]
        tasks = self._query_batched(
            session,
            (
                'select id, parent_id from Task where type_id is "{0}" '
                'and parent.id in ({{0}})'
            ).format(task_type_id),
            shot_ids,
        )
        versions = []
        if tasks:
            versions = self._query_batched(
                session,
                (
                    'select id, version, asset_id, task_id from AssetVersion '
                    'where is_published is True and task.id in ({0})'
                ),
                [task['id'] for task in tasks],
            )
        playable, fallbacks = self._select_playable(session, versions)
        shot_keys = dict(
            (shot['id'], self._shot_key(shot)) for shot in shots
        )
        playable.sort(key=lambda version: self._version_key(version, shot_keys))
        playable_shots = set(version['task']['parent_id'] for version in playable)
        version_shots = set(version['task']['parent_id'] for version in versions)
        unplayable_shots = version_shots - playable_shots
        shot_count = len(set(task['parent_id'] for task in tasks))
        missing = [
            shot for shot in shots
            if shot['id'] not in playable_shots
            and shot['id'] not in unplayable_shots
        ]
        no_mp4 = [
            shot for shot in shots
            if shot['id'] in unplayable_shots
        ]
        return playable, missing, no_mp4, shot_count, fallbacks

    def _select_playable(self, session, versions):
        '''Pick one playable version for each task and asset.'''
        if not versions:
            return [], []
        session.populate(
            versions,
            'components, components.file_type, components.name, '
            'task.name, task.type_id, task.parent_id, task.parent.name, '
            'asset.name, asset_id, task_id, version',
        )
        server = session.query('Location where name is "ftrack.server"').one()
        grouped = {}
        for version in versions:
            key = (version['task_id'], version['asset_id'])
            grouped.setdefault(key, []).append(version)

        playable = []
        fallbacks = []
        for group in grouped.values():
            group.sort(key=lambda version: version['version'] or 0, reverse=True)
            newest = group[0]
            picked = None
            for version in group:
                if self._has_server_mp4(server, version):
                    picked = version
                    break
            if picked is None:
                continue
            playable.append(picked)
            if picked['id'] != newest['id']:
                fallbacks.append(
                    _t(
                        'fallback_item',
                        picked['task']['parent']['name'],
                        picked['asset']['name'],
                        picked['version'],
                        newest['version'],
                    )
                )
        return playable, fallbacks

    def _has_server_mp4(self, server, version):
        for component in version['components']:
            for item in self._walk_components(component):
                if self._is_mp4(item) and self._on_server(server, item):
                    return True
        return False

    def _walk_components(self, component):
        stack = [component]
        seen = set()
        while stack:
            current = stack.pop()
            identity = current['id']
            if identity in seen:
                continue
            seen.add(identity)
            yield current
            try:
                members = current['members']
            except Exception:
                members = None
            if not members or members is ftrack_api.symbol.NOT_SET:
                continue
            stack.extend(members)

    def _is_mp4(self, component):
        file_type = (component['file_type'] or '').lower().lstrip('.')
        if file_type == 'mp4':
            return True
        name = (component['name'] or '').lower()
        return name == 'ftrackreview-mp4' or name.startswith('ftrackreview-mp4-') or name.endswith('.mp4')

    def _on_server(self, server, component):
        try:
            return server.get_component_availability(component) > 0
        except Exception:
            return False

    def _create_list(self, session, user_id, project, title, versions, notes):
        category = self._list_category(session)
        data = {
            'name': title,
            'owner': session.get('User', user_id),
            'project': project,
            'category': category,
        }
        if self._has_attribute(session, 'AssetVersionList', 'description'):
            data['description'] = self._output_description(len(versions), notes)
        asset_list = session.create('AssetVersionList', data)
        for version in versions:
            asset_list['items'].append(version)
        return _t('internal_list_created', title, len(versions))

    def _create_review(self, session, project, title, versions, notes):
        data = {
            'name': title,
            'project': project,
            'description': self._output_description(len(versions), notes),
        }
        review = session.create('ReviewSession', data)
        sort_name = self._sort_attribute(session)
        for index, version in enumerate(versions, start=1):
            shot_name = version['task']['parent']['name']
            task_name = version['task']['name']
            asset_name = version['asset']['name']
            object_data = {
                'name': '{0} · {1}'.format(shot_name, task_name),
                'description': asset_name,
                'version': _t('version_label', version['version']),
                'review_session': review,
                'asset_version': version,
            }
            if sort_name:
                object_data[sort_name] = index
            session.create('ReviewSessionObject', object_data)
        return _t('client_review_created', title, len(versions))

    def _list_category(self, session):
        categories = session.query('ListCategory').all()
        for category in categories:
            if 'asset' in (category['name'] or '').lower():
                return category
        if categories:
            return categories[0]
        raise RuntimeError(_t('no_list_category'))

    def _output_description(self, count, notes):
        lines = [
            _t('output_description', count)
        ]
        lines.extend(notes)
        return '\n'.join(lines)

    def _title(self, type_name, contexts, shots):
        if len(contexts) == 1:
            context_name = contexts[0]['name']
        else:
            parent_names = set(shot['parent']['name'] for shot in shots)
            context_name = parent_names.pop() if len(parent_names) == 1 else _t('selection')
        stamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M')
        return _t('title', type_name, context_name, stamp)

    def _empty_message(self, type_name, shot_count, missing, no_mp4):
        lines = [
            _t('empty_summary', shot_count),
            _t('empty_detail', type_name),
        ]
        lines.extend(self._skip_notes(missing, no_mp4))
        return '\n'.join(lines)

    def _skip_notes(self, missing, no_mp4):
        notes = []
        if missing:
            notes.append(
                _t('skipped_unpublished', self._join_names(missing))
            )
        if no_mp4:
            notes.append(
                _t('skipped_no_mp4', self._join_names(no_mp4))
            )
        return notes

    def _fallback_notes(self, fallbacks):
        if not fallbacks:
            return []
        shown = fallbacks[:SKIP_LIMIT]
        line = _t('fallback_note', ', '.join(shown))
        if len(fallbacks) > SKIP_LIMIT:
            line = _t('and_more', line, len(fallbacks) - SKIP_LIMIT)
        return [line]

    def _join_names(self, shots):
        names = [shot['name'] for shot in shots]
        if len(names) <= SKIP_LIMIT:
            return ', '.join(names)
        return _t(
            'and_more', ', '.join(names[:SKIP_LIMIT]), len(names) - SKIP_LIMIT
        )

    def _task_type_options(self, session, shots):
        tasks = self._query_batched(
            session,
            'select id, type_id, type.name, parent_id from Task where parent.id in ({0})',
            [shot['id'] for shot in shots],
        )
        shots_by_type = {}
        names = {}
        task_type = {}
        for task in tasks:
            type_id = task['type_id']
            if not type_id:
                continue
            names[type_id] = task['type']['name']
            shots_by_type.setdefault(type_id, set()).add(task['parent_id'])
            task_type[task['id']] = type_id

        playable_by_type = dict((type_id, 0) for type_id in names)
        if task_type:
            versions = self._query_batched(
                session,
                (
                    'select id, version, asset_id, task_id from AssetVersion where '
                    'is_published is True and task.id in ({0})'
                ),
                list(task_type.keys()),
            )
            playable, _fallbacks = self._select_playable(session, versions)
            for version in playable:
                type_id = version['task']['type_id']
                playable_by_type[type_id] = playable_by_type.get(type_id, 0) + 1

        options = [
            {
                'label': '{0} · {1} · {2}'.format(
                    names[type_id],
                    _t('shots_count', len(shot_ids)),
                    _t('playable_count', playable_by_type.get(type_id, 0)),
                ),
                'value': type_id,
            }
            for type_id, shot_ids in shots_by_type.items()
        ]
        options.sort(key=lambda option: option['label'].lower())
        return options

    def _shots(self, session, contexts):
        found = {}
        for context in contexts:
            if context.entity_type == 'Shot':
                found[context['id']] = context
                continue
            rows = session.query(
                'select id, name, parent.name, link from Shot '
                'where ancestors.id is "{0}"'.format(context['id'])
            ).all()
            for shot in rows:
                found[shot['id']] = shot
        if found:
            session.populate(list(found.values()), 'name, parent.name, link')
        shots = list(found.values())
        shots.sort(key=self._shot_key)
        return shots

    def _shot_key(self, shot):
        try:
            link = shot['link']
        except Exception:
            link = None
        if link and link is not ftrack_api.symbol.NOT_SET:
            return tuple(
                self._natural_key(item.get('name', '')) for item in link
            )
        return (self._natural_key(shot['name']),)

    def _version_key(self, version, shot_keys):
        shot_id = version['task']['parent_id']
        return (
            shot_keys.get(shot_id, ()),
            self._natural_key(version['task']['name']),
            self._natural_key(version['asset']['name']),
            version['version'] or 0,
        )

    def _natural_key(self, value):
        parts = re.split(r'(\d+)', value or '')
        key = []
        for part in parts:
            if part.isdigit():
                key.append((0, int(part)))
            else:
                key.append((1, part.lower()))
        return tuple(key)

    def _query_batched(self, session, expression, entity_ids):
        found = []
        entity_ids = list(entity_ids)
        for start in range(0, len(entity_ids), BATCH_SIZE):
            chunk = entity_ids[start:start + BATCH_SIZE]
            quoted = ', '.join('"{0}"'.format(entity_id) for entity_id in chunk)
            found.extend(session.query(expression.format(quoted)).all())
        return found

    def _contexts(self, session, entities):
        if not entities:
            return []
        contexts = []
        for entity_type, entity_id in entities:
            if entity_type in NON_CONTEXTS or str(entity_type).endswith('Component'):
                return []
            contexts.append(session.get(entity_type, entity_id))
        return contexts

    def _project(self, entity):
        if entity.entity_type == 'Project':
            return entity
        return entity['project']

    def _flag(self, value):
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.lower() in ('true', '1', 'yes', 'on')
        return False

    def _has_attribute(self, session, entity_type, name):
        try:
            return name in session.types[entity_type].attributes
        except Exception:
            return False

    def _sort_attribute(self, session):
        for name in ('sort_order', 'index', 'position'):
            if self._has_attribute(session, 'ReviewSessionObject', name):
                return name
        return None

    def _set_job(self, session, job, status, description):
        job['status'] = status
        job['data'] = json.dumps({'description': description})
        session.commit()


def register(session, **kw):
    if not isinstance(session, ftrack_api.Session):
        return
    GetLatestPlayableByType(session).register()


def _run_job_process(path):
    '''Run one submitted form from a detached process.'''
    with open(path, 'r') as handle:
        payload = json.load(handle)
    try:
        os.remove(path)
    except OSError:
        pass
    GetLatestPlayableByType(None)._run(
        payload['user_id'],
        payload['context_keys'],
        payload['task_type_id'],
        payload['internal_list'],
        payload['client_review'],
    )


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    if len(sys.argv) >= 3 and sys.argv[1] == '--run-job':
        _run_job_process(sys.argv[2])
    else:
        session = ftrack_api.Session(auto_connect_event_hub=True)
        register(session)
        logging.info(
            'Registered actions and listening for event. Use Ctrl-C to abort.'
        )
        session.event_hub.wait()
