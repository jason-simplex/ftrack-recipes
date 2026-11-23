# Next Task Template

Apply a project task template in one submit: wrap the tasks in one or two new objects, create a numbered series such as `shot01`–`shot03`, and repeat a task type when you need more than one.

## ✨ Features

- One form. Pick a template, up to two object types, how many objects, and a count per task type.
- Object types come from the project's Workflow Schema, such as Folder, Sequence, Shot, or Asset Build.
- The outer object is created once. The deepest object is created as many times as you ask.
- Several tasks of the same type get unique names. Names already used by siblings are skipped.
- Submit returns immediately. A background Job does the creation.

## 🌟 Highlights

- Select `seq01`, set the second object to Shot, name it `shot`, and set **How many objects** to `3`. You get `shot01`, `shot02`, and `shot03`, each with the template tasks.
- **Count per task type** of `1` keeps the type name. A higher count creates `Name_01`, `Name_02`, and so on.
- Leave an object as **None** to skip that level and create tasks directly on the selection.

## 🧭 How to use

1. Select a Project, Folder, Sequence, Shot, or Asset Build. The selection must belong to one project.
2. Run **Next task template**.
3. Choose the task template.
4. Set **First object** and **Second object**, and type a name for each one you use.
5. Set **How many objects** and **Count per task type**.
6. Submit. The page replies at once. Open **Jobs** for `Creating 1/3: shot01` and the final list.

Restart the action process after you update this hook, so ftrack loads the new file.

## 🛠️ Troubleshooting

- **The action is missing.** The selection is a Task, Asset, Asset Version, or it spans more than one project.
- **The form says the schema has no task templates.** Add a template to the project's Workflow Schema first.
- **Submit spins, then times out.** The running process is still an older copy of the hook. Restart Connect or the action listener and run it again.
- **The Job stays on "Preparing task template...".** The background process did not finish opening a session. Check the terminal that launched the action.
- **Expected names were skipped.** A sibling already has that name. The action uses the next free name instead of renaming what is there.

## Install and setup

Please refer to the main ftrack-recipes python guide.

## Dependencies

- ftrack_action_handler
- ftrack_python_api
