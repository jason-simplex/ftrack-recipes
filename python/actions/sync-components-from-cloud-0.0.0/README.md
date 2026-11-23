# Sync Components from Cloud

Copy files that were dragged onto ftrack from `ftrack.server` onto this session's custom location. The saved path stays `project / hierarchy / asset / version / name.ext`.

## ✨ Features

- Run it on one component, one or more Asset Versions, or an Asset Version List.
- Copy only files that are on `ftrack.server`.
- **Skip review proxies and thumbnails** is on by default.
- **Remove source files from ftrack.server** is off by default. Leave it off to keep both the cloud URL and the local path on the component.
- A zip is unpacked. Each file inside is published on the same Asset Version, and videos are sent for review.
- Submit returns immediately. The Job lists each saved path.

## 🌟 Highlights

- An outside artist can drop files on the ftrack website. A studio user then syncs them onto the NAS with recognizable names.
- The destination is the session's custom location, such as `custom.location1`, not `ftrack.server`.
- Review playback stays on `ftrack.server`. The source media stays on the NAS.
- The zip is only a wrapper. It is removed after every file inside it has been published.

## 🧭 How to use

1. Select a component, Asset Versions, or a List whose system type is asset version.
2. Run **Sync components from cloud to local**.
3. Choose whether to skip review proxies and thumbnails.
4. Choose whether to remove the cloud copy after a successful sync.
5. Submit. Open **Jobs** for `Syncing 3/12: ship.fbx` and the path list.

The session needs a custom location with a disk prefix and the standard structure. Restart the action process after you update this hook.

## 🛠️ Troubleshooting

- **The action is missing.** The selection is not a component, an Asset Version, or an Asset Version List with items.
- **"No custom location is configured for this session."** This session has no usable location outside the built-in `ftrack.*` locations.
- **Nothing to sync.** Those components are not on `ftrack.server`, or they were skipped as review proxies and thumbnails.
- **A file is named `thumbnailjpg`.** Remove that component from the custom location and sync it again. New syncs keep the dot in the extension.
- **The cloud row disappeared while remove was off.** Sync again only if the file is still on `ftrack.server`. A file already removed from the server is not restored.
- **A zip is still there after a failed run.** The publish was incomplete, so the zip is kept. Run the action again. Files already published are skipped.
- **The page spins until it times out.** Restart Connect or the action listener so it is running this version, then check **Jobs**.

## Install and setup

Please refer to the main ftrack-recipes python guide.

## Dependencies

- ftrack_action_handler
- ftrack_python_api
