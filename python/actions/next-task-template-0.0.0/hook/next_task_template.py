#!/usr/bin/env python
# :coding: utf-8
# :copyright: Copyright (c) 2026 bigyellow

import json
import logging
import os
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

ON_SELECTION = 'selected'


class NextTaskTemplate(BaseAction):
    '''Create template tasks under a new schema object, with repeated types.'''

    label = 'Next task template'
    identifier = 'com.ftrack.recipes.next_task_template'
    description = (
        'Apply a task template under one or two new objects, '
        'and create several tasks of the same type.'
    )
    icon = 'https://pipedream.com/s.v0/app_Gehpke/logo/96'

    def discover(self, session, entities, event):
        contexts = self._contexts(session, entities)
        if not contexts:
            return False
        project_ids = set(self._project(context)['id'] for context in contexts)
        return len(project_ids) == 1

    def interface(self, session, entities, event):
        # A submitted form must run launch. Returning another form here is
        # ignored by the web client, so the action looks like it did nothing.
        if event['data'].get('values', {}):
            return None

        contexts = self._contexts(session, entities)
        if not contexts:
            return None

        project = self._project(contexts[0])
        return self._setup_form(session, project['project_schema'])

    def launch(self, session, entities, event):
        '''Return immediately. A separate process creates the Job and the tasks.

        The web client waits until this callback replies. Opening another
        ftrack session, or creating entities, on this process keeps that
        reply from being sent, so the page spins until it times out.
        '''
        values = event['data'].get('values', {})
        context_keys, raw_levels, count, object_count, error = (
            self._read_form(entities, values)
        )
        if error:
            return {'success': False, 'message': error}

        payload = {
            'user_id': event['source']['user']['id'],
            'context_keys': context_keys,
            'template_id': values.get('template_id'),
            'count': count,
            'raw_levels': raw_levels,
            'object_count': object_count,
        }
        handle, path = tempfile.mkstemp(prefix='next-task-template-', suffix='.json')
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
                'message': 'Could not start the background job: {0}'.format(error),
            }

        return {
            'success': True,
            'message': (
                'Creating tasks in the background. '
                'Progress and the result are in Jobs.'
            ),
        }

    def _read_form(self, entities, values):
        '''Read the submitted form without calling the API.

        Return context keys, wrapper levels, counts, and an error message.
        '''
        if not entities:
            return None, None, None, None, (
                'Select a project, folder, sequence, shot, or asset build.'
            )
        context_keys = []
        for entity_type, entity_id in entities:
            if entity_type in NON_CONTEXTS or str(entity_type).endswith('Component'):
                return None, None, None, None, (
                    'Select a project, folder, sequence, shot, or asset build.'
                )
            context_keys.append([entity_type, entity_id])

        if not values.get('template_id'):
            return None, None, None, None, 'Choose a task template.'

        count = self._as_count(values.get('count'))
        if count < 1:
            return None, None, None, None, (
                'Count per task type must be at least 1.'
            )

        raw_levels = []
        for type_key, name_key, label in (
            ('container_type', 'container_name', 'first object'),
            ('container_type_2', 'container_name_2', 'second object'),
        ):
            type_id = values.get(type_key)
            if not type_id or type_id == ON_SELECTION:
                continue
            base_name = (values.get(name_key) or '').strip()
            if not base_name:
                return None, None, None, None, (
                    'Enter a name for the {0}.'.format(label)
                )
            raw_levels.append([type_id, base_name, label])

        object_count = self._as_count(values.get('object_count')) or 1
        if object_count < 1:
            return None, None, None, None, (
                'How many objects must be at least 1.'
            )
        if object_count > 1 and not raw_levels:
            return None, None, None, None, (
                'Choose an object type before creating several of them.'
            )
        return context_keys, raw_levels, count, object_count, None

    def _run(
        self, user_id, context_keys, template_id, count, raw_levels, object_count
    ):
        '''Create the Job, then the objects and tasks, in this process.'''
        # The action reply is sent by the parent process. Wait until that
        # reply can leave before this process opens its own server connection.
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
                        {'description': 'Preparing task template...'}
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
                    'Select objects from a single project.',
                )
                return

            template = session.get('TaskTemplate', template_id)
            if template is None:
                self._set_job(session, job, 'failed', 'Choose a task template.')
                return
            items = self._template_items(template)
            if not items:
                self._set_job(
                    session, job, 'failed',
                    'The template "{0}" has no task types.'.format(template['name']),
                )
                return

            levels = []
            for type_id, base_name, label in raw_levels:
                entity_type, resolved_name, error = self._resolve_level(
                    session, type_id, base_name, label
                )
                if error:
                    self._set_job(session, job, 'failed', error)
                    return
                if entity_type:
                    levels.append((entity_type, resolved_name))

            project = self._project(contexts[0])
            schema = project['project_schema']
            typed_counts = [(task_type, count) for task_type in items]
            total = object_count * len(contexts) if levels else len(contexts)
            done = 0
            object_names = []
            task_total = 0

            for context in contexts:
                parent = context
                repeated_level = None
                if levels:
                    outer = levels[:-1]
                    repeated_level = levels[-1]
                    for entity_type, base_name in outer:
                        parent = self._create_container(
                            session, schema, entity_type, base_name, parent, project
                        )
                        object_names.append(parent['name'])

                if repeated_level is None:
                    targets = [parent]
                elif object_count == 1:
                    entity_type, base_name = repeated_level
                    parent = self._create_container(
                        session, schema, entity_type, base_name, parent, project
                    )
                    object_names.append(parent['name'])
                    targets = [parent]
                else:
                    entity_type, base_name = repeated_level
                    names = self._allocate_numbered(
                        base_name, object_count, self._child_names(parent)
                    )
                    targets = []
                    for name in names:
                        container = self._create_named_container(
                            session, schema, entity_type, name, parent, project
                        )
                        targets.append(container)

                for target in targets:
                    done += 1
                    taken = self._child_names(target)
                    for task_type, task_count in typed_counts:
                        for name in self._allocate_names(
                            task_type['name'], task_count, taken
                        ):
                            self._create_task(
                                session, schema, target, project, task_type, name
                            )
                            taken.add(name)
                            task_total += 1
                    if repeated_level is not None and object_count > 1:
                        object_names.append(target['name'])
                    self._set_job(
                        session,
                        job,
                        'running',
                        'Creating {0}/{1}: {2}'.format(
                            done, total, target['name']
                        ),
                    )

            preview = ', '.join(object_names[:40])
            if len(object_names) > 40:
                preview = '{0}, and {1} more'.format(
                    preview, len(object_names) - 40
                )
            summary = 'Created {0} object(s) and {1} task(s).'.format(
                len(object_names), task_total
            )
            if preview:
                summary = '{0}\n{1}'.format(summary, preview)
            self._set_job(session, job, 'done', summary)
        except Exception as error:
            self.logger.exception('Failed to create tasks from template')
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
                        'Failed to create tasks: {0}'.format(error),
                    )
                except Exception:
                    self.logger.exception(
                        'Could not mark the task template job as failed'
                    )
        finally:
            session.close()

    def _set_job(self, session, job, status, description):
        job['status'] = status
        job['data'] = json.dumps({'description': description})
        session.commit()

    def _contexts(self, session, entities):
        if not entities:
            return []
        contexts = []
        for entity_type, entity_id in entities:
            if entity_type in NON_CONTEXTS or entity_type.endswith('Component'):
                return []
            contexts.append(session.get(entity_type, entity_id))
        return contexts

    def _project(self, entity):
        if entity.entity_type == 'Project':
            return entity
        return entity['project']

    def _setup_form(self, session, schema):
        templates = sorted(
            schema['task_templates'], key=lambda template: template['name'].lower()
        )
        if not templates:
            return [{
                'type': 'label',
                'value': 'This project schema has no task templates.',
            }]

        container_options = [{
            'label': 'None',
            'value': ON_SELECTION,
        }]
        for name, object_type_id, _entity_type in self._object_types(session, schema):
            container_options.append({
                'label': name,
                'value': object_type_id,
            })

        return [
            {
                'label': 'Task template',
                'type': 'enumerator',
                'name': 'template_id',
                'value': templates[0]['id'],
                'data': [
                    {'label': template['name'], 'value': template['id']}
                    for template in templates
                ],
            },
            {
                'label': 'First object',
                'type': 'enumerator',
                'name': 'container_type',
                'value': ON_SELECTION,
                'data': container_options,
            },
            {
                'label': 'First object name',
                'type': 'text',
                'name': 'container_name',
                'empty_text': 'Folder, Sequence, ... created under the selection',
            },
            {
                'label': 'Second object',
                'type': 'enumerator',
                'name': 'container_type_2',
                'value': ON_SELECTION,
                'data': container_options,
            },
            {
                'label': 'Second object name',
                'type': 'text',
                'name': 'container_name_2',
                'empty_text': 'Shot, Asset Build, ... created under the first object',
            },
            {
                'label': 'How many objects',
                'type': 'number',
                'name': 'object_count',
                'value': 1,
            },
            {
                'label': 'Count per task type',
                'type': 'number',
                'name': 'count',
                'value': 1,
            },
            {
                'type': 'label',
                'value': (
                    'How many objects applies to the deepest object. '
                    '3 with the name shot creates shot01, shot02, shot03, '
                    'and each one receives the tasks. '
                    'Leave an object as None to skip that level. '
                    'Count per task type: 1 keeps the type name. More than 1 '
                    'creates Name_01, Name_02, and skips names that already exist.'
                ),
            },
        ]

    def _object_types(self, session, schema):
        links = session.query(
            'select object_type_id from ProjectSchemaObjectType '
            'where project_schema_id is "{0}"'.format(schema['id'])
        ).all()
        found = []
        for link in links:
            object_type_id = link['object_type_id']
            entity_type = self._entity_type_for_object_type(session, object_type_id)
            if not entity_type:
                continue
            object_type = session.get('ObjectType', object_type_id)
            found.append((object_type['name'], object_type_id, entity_type))
        found.sort(key=lambda item: item[0].lower())
        return found

    def _entity_type_for_object_type(self, session, object_type_id):
        for entity_type, entity_class in session.types.items():
            attribute = entity_class.attributes.get('object_type_id')
            if attribute is None:
                continue
            if getattr(attribute, 'default_value', None) == object_type_id:
                return entity_type
        return None

    def _template_items(self, template):
        task_types = [item['task_type'] for item in template['items']]
        task_types.sort(key=lambda task_type: task_type['name'].lower())
        return task_types

    def _as_count(self, value):
        if value in (None, ''):
            return 0
        try:
            return max(0, int(float(value)))
        except (TypeError, ValueError):
            return 0

    def _child_names(self, parent):
        children = parent['children']
        if not children or children is ftrack_api.symbol.NOT_SET:
            return set()
        return set(child['name'] for child in children)

    def _allocate_names(self, base, count, taken):
        '''Return *count* free names based on *base*.'''
        used = set(taken)
        names = []
        if count == 1:
            number = 1
            while True:
                candidate = base if number == 1 else '{0}_{1:02d}'.format(base, number)
                number += 1
                if candidate not in used:
                    return [candidate]
        number = 1
        while len(names) < count:
            candidate = '{0}_{1:02d}'.format(base, number)
            number += 1
            if candidate in used:
                continue
            used.add(candidate)
            names.append(candidate)
        return names

    def _allocate_numbered(self, base, count, taken):
        '''Return ``shot01`` style names, skipping ones already taken.'''
        used = set(taken)
        names = []
        number = 1
        while len(names) < count:
            candidate = '{0}{1:02d}'.format(base, number)
            number += 1
            if candidate in used:
                continue
            used.add(candidate)
            names.append(candidate)
        return names

    def _resolve_level(self, session, type_id, name, label):
        '''Return entity type and name for one wrapper level.

        ``None, None, None`` means this level is skipped. A string in the
        third position is an error message.
        '''
        if not type_id or type_id == ON_SELECTION:
            return None, None, None
        base_name = (name or '').strip()
        if not base_name:
            return None, None, 'Enter a name for the {0}.'.format(label)
        entity_type = self._entity_type_for_object_type(session, type_id)
        if entity_type is None:
            return None, None, 'That object type cannot be created from the API.'
        return entity_type, base_name, None

    def _create_container(
        self, session, schema, entity_type, base_name, parent, project
    ):
        name = self._allocate_names(base_name, 1, self._child_names(parent))[0]
        return self._create_named_container(
            session, schema, entity_type, name, parent, project
        )

    def _create_named_container(
        self, session, schema, entity_type, name, parent, project
    ):
        data = {
            'name': name,
            'parent': parent,
            'project': project,
        }
        try:
            statuses = schema.get_statuses(entity_type)
        except Exception:
            statuses = []
        if statuses:
            data['status'] = statuses[0]
        return session.create(entity_type, data)

    def _create_task(self, session, schema, parent, project, task_type, name):
        data = {
            'name': name,
            'parent': parent,
            'project': project,
            'type': task_type,
        }
        try:
            statuses = schema.get_statuses('Task', type_id=task_type['id'])
        except Exception:
            statuses = []
        if statuses:
            data['status'] = statuses[0]
        return session.create('Task', data)


def register(session, **kw):
    if not isinstance(session, ftrack_api.Session):
        return
    NextTaskTemplate(session).register()


def _run_job_process(path):
    '''Run one submitted form from a detached process.'''
    with open(path, 'r') as handle:
        payload = json.load(handle)
    try:
        os.remove(path)
    except OSError:
        pass
    NextTaskTemplate(None)._run(
        payload['user_id'],
        payload['context_keys'],
        payload['template_id'],
        payload['count'],
        payload['raw_levels'],
        payload['object_count'],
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
