# Sync Components from Cloud

Action to copy components uploaded to ftrack.server onto the session's
custom location, keeping the project, hierarchy, asset, version, and file name.

## Scope

-   Register the action with ftrack-action-handler.
-   Run it on a component, one or more Asset Versions, or an Asset Version List.
-   Skip review proxies and thumbnails, or remove the cloud copy, from two switches.
-   Unpack a zip and publish each file inside it. Videos are sent for review.
-   Return immediately and list each saved path in a background Job.

## Install and setup

Please refer to the main ftrack-recipes python guide.

## Dependencies

-   ftrack_action_handler
-   ftrack_python_api
