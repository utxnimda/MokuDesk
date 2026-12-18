import type { InstalledModule } from './packages';

export type BuiltinPage = 'workspace' | 'settings' | 'packages' | 'diagnostics' | 'version';
export type Route = BuiltinPage | { kind: 'module'; id: string };
export function moduleRoute(id: string): Route {
  return { kind: 'module', id };
}

// Persisted IDs identify packages. Only the shell creates a built-in route.
export function resolveRoute(route: Route, enabled: readonly InstalledModule[]) {
  if (typeof route === 'string') return { page: route, selected: undefined };
  const selected = enabled.find(item => item.id === route.id);
  return { page: selected ? undefined : 'packages' as const, selected };
}
