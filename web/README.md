# ChatLPT's web app

React, TypeScript, Vite and Tailwind, with shadcn/ui components. The stack, the conventions and how it talks to
the backend are in [docs/FRONTEND.md](../docs/FRONTEND.md); the look in [docs/DESIGN.md](../docs/DESIGN.md).

```sh
corepack enable       # the pnpm that package.json names
pnpm install
pnpm dev              # http://localhost:5173; /api goes to http://localhost:3050, or CHATLPT_DEV_API
pnpm lint && pnpm typecheck && pnpm test
pnpm build            # web/dist, which `chatlpt serve` serves
```

`pnpm e2e:draw` and `pnpm e2e:voice` drive a deployed app in a browser and **spend money**: see the head of each
file in `e2e/`.

`pnpm.overrides` in `package.json` holds three indirect dependencies at versions without a known advisory. Drop
an entry once the package that asks for the old version (`shadcn`, `@tailwindcss/typography`) has moved;
`pnpm audit --prod` says whether it may go.
