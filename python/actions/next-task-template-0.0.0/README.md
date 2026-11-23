# Next Task Template

Action to apply a task template under one or two new objects, and to
create several numbered objects with repeated tasks of the same type.

## Scope

-   Register the action with ftrack-action-handler.
-   Offer one form: template, up to two object types, how many objects, and a count per task type.
-   Number the deepest objects, for example shot01, shot02, shot03.
-   Create several tasks of the same type and skip names that already exist.
-   Return immediately and create the result in a background Job.

## Install and setup

Please refer to the main ftrack-recipes python guide.

## Dependencies

-   ftrack_action_handler
-   ftrack_python_api
