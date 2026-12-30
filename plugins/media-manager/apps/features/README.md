# Browser Features

The 0.20.1 development version has four top-level tabs.

| Tab | Feature | Scope |
| --- | --- | --- |
| 作品库 (default) | `catalog-library` | Cards, list and editable table, classification filters, album details, playback and source imports |
| 人物与组织 | `people-catalog` | People, characters, organizations and credits |
| [站点收集](site-collection/README.md) | `site-collection` | Independent yande.re Pool and Post progress, review and confirmed sync |
| 库管理 | `collection-detail` | Resource libraries (资源库目录), shortcut indexes (索引目录), shared configuration and enum settings |

The composition root creates a single library session for the shared configuration and a single editable table. The two library layouts supply a mount point and ordered record identities. Opening 库管理 does not load the editable table. Older workspace settings keep their feature order and custom labels. The former default label 作品数据 maps to 库管理 on read.

The work library includes [image albums](image-manager/README.md) in its combined
search, sorting and pagination. The album category uses the same navigation,
cards and detail interaction with its own sources, versions, local reader,
thumbnail cache, cover selection and inventory.

The application ignores retired `collection-info`, `image-manager` and `directory-organizer`
entries in existing workspace navigation settings. Historical collection data,
archive receipts and completion marks remain in the workspace. The shared
[organizer backend](directory-organizer/README.md) supplies rules for
[media-intake](../../skills/media-intake/SKILL.md). The directory review panel
under 库管理 → 资源库目录 → 目录核对 checks one directory at a time and
allows marking or unmarking completion. It never moves or renames media.

The library reuses the collection catalog and editor rather than introducing a
parallel work store. Each root record remains an independent work. Series are
typed classification references; changing a classification never moves media,
merges records, or regenerates shortcuts. Provider search/snapshot requests run
on the network queue; only confirmed imports use the shared catalog writer.
Cover previews share this confirmation flow. Downloaded covers are validated
with Pillow and stored in the workspace as content-addressed local assets; normal
card/detail rendering never contacts Bangumi. A cover-only update preserves the
existing subject/episode snapshot and resource bindings.

Within the preserved standalone application, feature modules register through
`window.JpTvBrowseFeatureRegistry`. This is an internal compatibility API, not an
MokuDesk plugin API; the host only sees the `nimda-workspace` module contract:

```js
window.JpTvBrowseFeatureRegistry.register({
  id: "example",
  label: "示例功能",
  tabId: "tab-example",
  viewId: "example-view",
  order: 30,
  init(ctx) {},
  activate(ctx) {},
  deactivate(ctx) {},
  refreshAfterConfig(ctx) {},
});
```

The Vue shell starts from `apps/framework/frontend/src/main.js`. Shared
`appearance.js` manages theme/font preferences and `feature-host.js` manages
registration, tab switching and lifecycle callbacks. Feature directories own
their page-specific state and behavior: the collection table controller lives in
`collection-detail/frontend/table-controller.js`, while its sibling `index.js`
owns shortcut and resource-library views. Shared modules receive explicit
callbacks and do not import collection-table state.

Reusable primitives belong to framework-owned `common`, not a sibling feature:
`apps/framework/frontend/src/common/` and
`apps/framework/backend/work_catalog_yaml/common/`. Features use
`window.NimdaCommon` for registration, escaping, preferences and request helpers;
backend adapters use `common.http.error_response` so handled exceptions retain
their diagnostic stack in the operation log. Domain rules remain in the feature.

Use `ctx.fetchJson` for API operations and `ctx.setStatus` for visible results /
validation errors. Both feed the shared operation-details panel. Persistent
logs live in the external workspace under `data/framework/logs/operations/`.
HTTP routes and static mounts are assembled in
`apps/composition/backend/media_manager_app/application.py`.

Tab labels and order come from the workspace app config first:
`<workspace>/config/framework/app.yaml` → `app.features`.
The feature module's `label` and `order` are only defaults.
