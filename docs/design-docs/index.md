# Design documents

| Document | What it covers | Verified against code |
| --- | --- | --- |
| [core-beliefs.md](core-beliefs.md) | Operating principles for humans and agents | n/a |
| [decisions.md](decisions.md) | Accepted owner decisions, D1 onward | n/a |
| [streaming-through-the-engine.md](streaming-through-the-engine.md) | Generic streaming design for builder-core | Implemented in builder-core since `ad6bba9`; its status line says where the design has moved |
| [builder-core-in-chatlpt.md](builder-core-in-chatlpt.md) | How ChatLPT uses builder-core: key classes on both sides of the boundary, and the startup, discovery, reply, image and cost flows | Classes, routes and calls checked by reading on 2026-12-16, at pin `c180610` |
