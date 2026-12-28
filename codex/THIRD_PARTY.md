# Third-party text in this plugin

Some reference files under `skills/` are shortened and rewritten from other projects. They are read by the stage skills; they are not skills of their own.

| File | From | Source commit |
|---|---|---|
| `skills/ship-build/references/debugging.md` | `skills/engineering/diagnosing-bugs` | 6634aff |
| `skills/ship-build/references/testing.md` | `skills/engineering/tdd` | 6634aff |
| `skills/ship-spec/references/interface-design.md` | `skills/engineering/codebase-design` | 6634aff |
| the questioning rule in `skills/ship-intent/SKILL.md` | `skills/productivity/grilling` | 6634aff |

Source: https://github.com/mattpocock/skills. To refresh: compare these folders between the commit above and the newest one, take what helps, keep the kit's gates, and update the commit here.

A few ideas (testing a shared assumption after repeated failed fixes, naming the fact a change is safe because of, judging a test by two edits) follow pstack (https://github.com/cursor/plugins/tree/main/pstack, MIT); they are written in the kit's own words.

## Decision log

`skills/ship-build/references/decision-log.md` and `scripts/decision-log.py` are adapted from `pstack/skills/show-me-your-work` in https://github.com/cursor/plugins (MIT, repository at commit 3f7f415). Changed: the script is Python, the log is committed with the work, and the transcript audit and the second-vendor review are left out.

## Licence of mattpocock/skills

    MIT License
    
    Copyright (c) 2026 Matt Pocock
    
    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:
    
    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.
    
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.

## Licence of pstack

    MIT License
    
    Copyright (c) 2026 Lauren Tan
    
    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:
    
    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.
    
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
