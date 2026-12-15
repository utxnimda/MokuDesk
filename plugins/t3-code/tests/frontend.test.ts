import { describe, expect, it } from 'vitest';
import {
  buildMcpSnippet,
  RECOMMENDED_FORK_URL,
  resolveEffectiveT3Theme,
  stateLabel,
  T3_IFRAME_SANDBOX,
  T3_INDEPENDENT_THEMES,
  t3SourceLabel,
  t3ThemeLabel,
  validateLoopbackProxyUrl,
} from '../integrations/opendesk/frontend/state';

describe('t3-code frontend helpers', () => {
  it('accepts only distinct loopback HTTP proxy URLs', () => {
    const wrapper = 'http://127.0.0.1:50000';
    expect(validateLoopbackProxyUrl('http://127.0.0.1:51234/', wrapper)).toBe('http://127.0.0.1:51234/');
    for (const invalid of [
      '',
      'http://127.0.0.1:50000/',
      'https://127.0.0.1:51234/',
      'http://localhost:51234/',
      'http://user:pass@127.0.0.1:51234/',
      'http://example.com:51234/',
      'javascript:alert(1)',
    ]) {
      expect(validateLoopbackProxyUrl(invalid, wrapper)).toBe('');
    }
  });

  it('exposes complete web-app sandbox capabilities without host escape', () => {
    expect(T3_IFRAME_SANDBOX).toContain('allow-scripts');
    expect(T3_IFRAME_SANDBOX).toContain('allow-same-origin');
    expect(T3_IFRAME_SANDBOX).toContain('allow-forms');
    expect(T3_IFRAME_SANDBOX).toContain('allow-modals');
    expect(T3_IFRAME_SANDBOX).toContain('allow-downloads');
    expect(T3_IFRAME_SANDBOX).not.toContain('allow-top-navigation');
  });

  it('formats labels and points to recommended fork cleanly', () => {
    expect(RECOMMENDED_FORK_URL).toBe('https://github.com/utxnimda/t3code');
    expect(stateLabel('running')).toBe('运行中');
    expect(stateLabel('starting')).toBe('启动中');
    expect(t3SourceLabel('custom-repo')).toContain('源码仓');
    expect(t3SourceLabel('managed-cli')).toContain('t3.exe');
    expect(t3SourceLabel('local-bin')).toContain('.local/bin');
  });

  it('builds valid T3 Code settings.json MCP configuration snippet', () => {
    const parsed = JSON.parse(buildMcpSnippet('http://127.0.0.1:54321/mcp', 'tok-xyz'));
    expect(parsed.mcpServers.opendesk).toEqual({
      url: 'http://127.0.0.1:54321/mcp',
      headers: { Authorization: 'Bearer tok-xyz' },
    });
  });

  it('resolves unified host style vs independent style cleanly', () => {
    expect(T3_INDEPENDENT_THEMES.map((t) => t.id)).toEqual(['native', 'ocean', 'sakura', 'light', 'dusk', 'dark']);
    expect(t3ThemeLabel('native')).toBe('T3 原生');
    expect(
      resolveEffectiveT3Theme(
        { themeMode: 'host', independentTheme: 'dark', independentFrosted: false },
        'sakura',
        true,
      ),
    ).toEqual({ palette: 'sakura', frosted: true, transparentHost: true, hostBackdrop: 'transparent', wrapperTheme: 'sakura' });
    expect(
      resolveEffectiveT3Theme(
        { themeMode: 'independent', independentTheme: 'native', independentFrosted: true },
        'ocean',
        true,
      ),
    ).toEqual({ palette: 'native', frosted: false, transparentHost: false, hostBackdrop: 'opaque', wrapperTheme: undefined });
    expect(
      resolveEffectiveT3Theme(
        { themeMode: 'independent', independentTheme: 'dark', independentFrosted: true },
        'light',
        false,
      ),
    ).toEqual({ palette: 'dark', frosted: true, transparentHost: false, hostBackdrop: 'opaque', wrapperTheme: 'dark' });
    expect(
      resolveEffectiveT3Theme(
        { themeMode: 'independent', independentTheme: 'dark', independentFrosted: true },
        'dark',
        false,
      ),
    ).toEqual({ palette: 'dark', frosted: true, transparentHost: true, hostBackdrop: 'transparent', wrapperTheme: 'dark' });
  });
});
