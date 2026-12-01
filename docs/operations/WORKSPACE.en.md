# Workspace guide and shortcuts

[简体中文](WORKSPACE.zh-CN.md)

Dark is the default appearance. Settings → Appearance switches language and theme immediately and remembers your choice. Language changes preserve filenames, task names, collections, tags and processing values. Original engine diagnostics and older reports retain their source language.

Import checks run before editing. Choose tools on the left and adjust on the right; the upper panel switches between histogram, information and results. Switching tools with existing work offers a new independent task while retaining the current draft and results.

The filmstrip has one culling toolbar. Click a star to rate; click the active rating again to clear it. Pick, reject and clear flag are adjacent. Changes apply to the selected photos, or the current photo if no explicit selection exists. A striped rating group indicates mixed ratings. The **⋯ Manage sequence** sheet contains search, tags, inclusion, sorting and removal. Drag thumbnails to reorder; Esc cancels a drag.

| Action | Scope |
|---|---|
| Remove from task | Changes only this sequence; the asset remains in the library and other tasks |
| Include / Exclude | Retains the photo and controls participation in the next run |
| Remove from collection | Removes membership; retains the library asset |
| Move to Trash | Hides the asset from the normal library; restore in Trash. Existing tasks and frozen runs retain access |

Ratings, flags and tags are shared asset annotations. Undo restores only the fields affected by that action. Photo edits, processing parameters, annotations, sequence ordering and removal share one chronological history per task. History survives refresh, with a 50-command limit and a size budget for large edits. Discarding draft changes clears its history. Run cancellation and historical results remain in Task center.

Histogram channels include RGB, luminance, red, green and blue. Channel selection belongs to the task. Shadow and highlight percentages count preview pixels with any channel at 0 or 255. These describe the displayed preview and do not measure RAW sensor clipping.

| Action | Shortcut |
|---|---|
| Undo | ⌘ Z / Ctrl Z |
| Redo | ⇧ ⌘ Z / Ctrl Shift Z; also Ctrl Y on Windows |
| Save / Close task | ⌘/Ctrl S / ⌘/Ctrl W |
| Import / New task | ⌘/Ctrl O / ⌘/Ctrl T |
| Process | ⌘/Ctrl Enter |
| Switch tasks | Alt ← / → |
| Previous / Next photo | ← / → |
| Rate / Clear rating | 1–5 / 0 |
| Pick / Reject / Clear flag | P / X / U |
| Remove from task | Delete / Backspace |
| Multi-select / Range select | ⌘/Ctrl click / Shift click |
| Fit / Toggle tools | F / L |
| Temporary comparison | Hold \ |
| Cancel gesture / Close menu or panel | Esc |

Text fields retain native text undo. Numeric fields use Enter to commit and Esc to cancel. Arrow keys follow the legal parameter step, Shift increases the step, Alt dragging gives fine adjustment, and double clicking a slider resets its value. Rating and removal shortcuts do not run while typing.

Library Trash has its own persistent undo history, with the same buttons and shortcuts. Library and task histories remain independent.
