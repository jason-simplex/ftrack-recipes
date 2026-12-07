# Get latest playable by type

Collect the latest version that can play in the web player for one task type, across the selected shots, into one list. An Asset Version List is for the team. A Review Session is for a client.

## ✨ Features

- The selection can be a project, folder, sequence, episode, or a set of shots. The action finds the shots inside it.
- Task types come from tasks that exist on those shots. Choose one.
- Each option reads `Task type · 12 shots · 10 playable`. **Shots** counts shots that have this task. **Playable** counts versions that will be collected.
- For each asset on a task, the newest published version is used when it has an mp4 on `ftrack.server`. Otherwise the closest older version of that same asset is used.
- **Internal list** creates an Asset Version List for the team. It is on by default.
- **Client review** creates a Review Session. It is off by default, and sharing stays manual.
- Submit returns at once. Progress and the result are in Jobs.

## 🌟 Highlights

- Review editorial, lighting, animation, or compositing across a sequence without opening each shot.
- When the newest version has no proxy and an older one still does, the list keeps the older version and the Job records the change.
- Two tasks of the same type on one shot can each add a playable version. Both stay in shot order.

## 🧭 How to use

The words on the form come from `language.json`. The default is Chinese. Set `"language"` to `"en"` before you rely on the English labels below, then restart the action process.

1. Select a project, folder, sequence, episode, or several shots. They must belong to one project.
2. Run **Get latest playable by type**.
3. Choose a **Task type** and read the shot and playable counts.
4. Leave **Internal list** on for the team. Turn on **Client review** when you also want a Review Session. Keep at least one.
5. Submit. After **Started. See Jobs for progress.**, open Jobs for the result.
6. Open the list or Review Session. Its name is the task type, the selection, and the time it was created.

Restart Connect or the action listener after you update this action, so ftrack loads the new file.

## ❓ FAQ

- **The action is missing from the menu.** The selection is a task, asset, or version, or the selected objects belong to more than one project.
- **The option says 2 shots and 1 playable.** Two shots have this task, and only one has a version that can play. Shots with no published version are left out.
- **An older version is in the list.** The newest version has no mp4 on `ftrack.server`. The action used the closest older playable version. The Job names that version and why the newer one was skipped.
- **No list was created.** None of these tasks have a playable mp4. The Job stops without an empty list or an empty Review Session.
- **The client received no invite.** Client review only creates the Review Session. Share it from ftrack when you are ready.
- **Switch the interface to English.** Open `language.json` in this folder, set `language` to `en`, and restart the action process. The default is `zh`.
