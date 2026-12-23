# Shared Components (`components/`)

> **Scope:** Shared component rules and shadcn/ui policy under
> `frontend/components/`.
>
> **Maintenance:** Update when the primitive policy or a shared-component
> invariant changes. The component inventory lives in the code.

Inherits repository-wide rules from [`../../AGENTS.md`](../../AGENTS.md) and
frontend rules from [`../AGENTS.md`](../AGENTS.md).

Shared layout/infrastructure components live here; feature-specific components
go in `features/`.

## Rules

- **Never edit `ui/` files manually** — they are shadcn/ui primitives. Add
  components via `npx shadcn@latest add <component>`; do not create custom UI
  primitives.
- Card pages lay out through `page-sections.tsx` (`PageSections`, `Section`,
  `SectionRow`); the rule it encodes is in the frontend design-system
  contract. Skeletons use the same primitive, so a loaded page keeps the
  geometry its placeholder reserved.
- Use `cn()` for conditional classes; no direct axios calls (use TanStack
  Query); never skip loading/error states or TypeScript prop interfaces; no
  camelCase component file names.
- `header-messages.tsx` reads the shared backend credential health for every
  authenticated role. Keep polling/focus/event refreshes (the event reaches the
  browser's other tabs too), use the server health revision for dismissible
  incident IDs, and never infer validity from cached or locally completed work.
- Keep the sidebar player selector below the logo and above ordinary
  navigation. Selection persists through the player feature context; it must
  not silently track a player or start Riot synchronization.
- Show only the current player below sidebar search. Clicking that row opens
  the Tracked Players dialog in place without changing route. Keep the hidden
  View Tracked Players action at the bottom of the ordinary navigation group
  so it can be restored without recreating the trigger; the dialog remains the
  complete switching and management surface.
- Player Overview and Match History navigation links preserve the current
  URL's explicit `?puuid=`. Never rebuild those links from only the persisted
  account context because the URL is authoritative for the current tab.
