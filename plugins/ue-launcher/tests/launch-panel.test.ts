import { createSSRApp } from 'vue';
import { renderToString } from 'vue/server-renderer';
import { describe, expect, it } from 'vitest';
import LaunchPanel from '../integrations/opendesk/frontend/LaunchPanel.vue';
import type { Project, Target } from '../integrations/opendesk/frontend/types';

const editor: Target = {
  id: 'editor', kind: 'editor', platform: 'Win64', label: 'Unreal Editor',
  executable: 'C:/UE/UnrealEditor.exe', root: 'C:/UE', runnable: true,
  configuration: 'Development', buildable: true, buildConfigurations: ['Development', 'DebugGame'],
  freshness: 'current',
};

async function render(configuration: string, target: Target) {
  const project: Project = {
    id: 'app', path: 'C:/Game/App.uproject', name: 'App', engineRoot: 'C:/UE', extraRoots: [],
    client: '', stream: '', scanStatus: 'ready', targets: [target], selectedTarget: target.id,
    selectedPreset: 'test', presets: [{ name: 'test', options: { configuration } }],
  };
  return renderToString(createSSRApp(LaunchPanel, { project, pending: false, submit: async () => true }));
}

describe('Editor build receipts', () => {
  it('selects the receipt for the preset and keeps the default when following the target', async () => {
    const target = { ...editor, freshnessByConfiguration: { Development: 'current', DebugGame: 'stale' } } as const;
    expect(await render('DebugGame', target)).toContain('data-state="stale"');
    expect(await render('', target)).toContain('data-state="current"');
    expect(await render('Development', target)).toContain('data-state="current"');
  });

  it('never uses the default receipt for an unverified override', async () => {
    expect(await render('DebugGame', editor)).toContain('data-state="unknown"');
    expect(await render('Shipping', editor)).toContain('data-state="unknown"');
  });
});
