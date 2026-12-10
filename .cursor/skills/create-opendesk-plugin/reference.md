# OpenDesk Plugin Reference

## Module SDK Optional Capabilities

Request optional host extensions in `createModuleBridge(options)`:

| Option | Host API (`bridge.host`) | Purpose |
|---|---|---|
| *(default)* | `callWorker(method, params)` | Call registered Python worker RPCs |
| *(default)* | `surface.open/close/startDrag/setAlwaysOnTop` | Open optional transparent auxiliary window (`module-surface`) |
| *(default)* | `tools.list/grant/call/listModules/openModule` | Authorized cross-module read-only tool calls |
| `{ petPortraits: true }` | `petPortraits.list/frame/onChange` | Read-only avatar frames from registered companions |
| `{ companions: true }` | `companions.list/install/select` | Register validated custom companion from `<module_data>/companion-exports/<exportId>` |

## Hard Protocol Limits

- Max JSON-RPC request frame: `65,536` bytes (`64 KiB`)
- Max JSON-RPC response frame: `2,097,152` bytes (`2 MiB`)
- Single RPC timeout: `8` seconds (`hostApi: 1`)
- Forbidden method prefixes: `runtime.*`, `module.*`, or generic `shell`/`exec` names

## Data & Security Checklist

- [ ] All persistent JSON files carry `schemaVersion: 1` and use `write_json` atomic replacement.
- [ ] All secrets use `WindowsSecretStore`, never written to settings JSON or stderr logs.
- [ ] All outbound HTTP adapters enforce HTTPS (or loopback HTTP for local services) and bounded byte limits.
- [ ] `npm run test:architecture` passes with zero boundary violations.
