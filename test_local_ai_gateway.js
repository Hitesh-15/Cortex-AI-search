/**
 * Node checks for the private local AI gateway and the device-key gate.
 * Run: node test_local_ai_gateway.js
 */
const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

function boot(storageSeed = {}) {
    const store = { ...storageSeed };
    const session = {};
    const calls = [];
    const context = {
        console,
        performance: { now: () => Date.now() },
        AbortSignal: { timeout: () => new AbortController().signal },
        setTimeout,
        clearTimeout,
        URL,
        localStorage: {
            getItem: (k) => (k in store ? store[k] : null),
            setItem: (k, v) => { store[k] = String(v); },
            removeItem: (k) => { delete store[k]; }
        },
        sessionStorage: {
            getItem: (k) => (k in session ? session[k] : null),
            setItem: (k, v) => { session[k] = String(v); },
            removeItem: (k) => { delete session[k]; }
        },
        location: { origin: 'https://ai.ambulkar.com' },
        fetch: async (url, opts = {}) => {
            calls.push({ url: String(url), opts });
            const hit = context._routes.find((r) => String(url).includes(r.match));
            if (!hit) {
                const err = new Error('Failed to fetch');
                throw err;
            }
            return {
                ok: hit.status >= 200 && hit.status < 300,
                status: hit.status,
                json: async () => hit.body
            };
        },
        _routes: [],
        _calls: calls
    };
    context.window = context;
    vm.createContext(context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, 'src/core/device_key.js'), 'utf8'), context);
    vm.runInContext(fs.readFileSync(path.join(__dirname, 'src/core/local_ai_gateway.js'), 'utf8'), context);
    return context;
}

function testModelChoice() {
    const ctx = boot();
    const ai = ctx.CortexLocalAI;
    assert.strictEqual(
        ai.chooseInstalledModel(['qwen2.5:7b', 'gpt-oss:20b'], 'qwen2.5:7b'),
        'gpt-oss:20b',
        'legacy placeholder yields to gpt-oss:20b when it is installed'
    );
    assert.strictEqual(
        ai.chooseInstalledModel(['llama3:8b', 'gpt-oss:20b'], 'llama3:8b'),
        'llama3:8b',
        'an explicit installed choice is kept'
    );
    assert.strictEqual(
        ai.chooseInstalledModel(['llama3:8b', 'gpt-oss:20b'], ''),
        'gpt-oss:20b',
        'empty selection defaults to gpt-oss:20b'
    );
    assert.strictEqual(
        ai.chooseInstalledModel(['mistral:7b'], ''),
        'mistral:7b',
        'first installed model is used when the preferred model is absent'
    );
    console.log('PASS model choice');
}

async function testDetectAndNoFallback() {
    const ctx = boot();
    ctx._routes.push({
        match: '/api/tags',
        status: 200,
        body: { models: [{ name: 'qwen2.5:7b' }, { name: 'gpt-oss:20b' }] }
    });
    const found = await ctx.CortexLocalAI.detectModels('http://localhost:11434');
    assert.strictEqual(found.reachable, true);
    assert.deepStrictEqual(found.models, ['qwen2.5:7b', 'gpt-oss:20b']);
    assert.strictEqual(found.suggestedModel, 'gpt-oss:20b');
    assert.ok(found.hint === undefined);

    ctx.CortexLocalAI.saveConfig({
        enabled: true,
        endpoint: 'http://localhost:11434',
        model: 'gpt-oss:20b',
        allowOpenRouterFallback: false
    });
    assert.strictEqual(ctx.CortexLocalAI.allowsOpenRouterFallback(), false);

    const summary = await ctx.CortexLocalAI.summarizeStructured(
        'watchdog executive brief',
        'Copper',
        [{ title: 'Wire', snippet: 'Grid demand', url: 'https://example.com' }]
    );
    assert.strictEqual(summary.success, false);
    assert.strictEqual(summary.fallbackBlocked, true);
    assert.ok(!ctx._calls.some((c) => String(c.url).includes('openrouter.ai')), 'OpenRouter must not be called when fallback is off');
    assert.ok(summary.error.includes('localhost:11434'));
    assert.ok(summary.error.includes('https://ai.ambulkar.com'));
    assert.ok(!/ollama/i.test(summary.error));
    assert.ok(summary.error.toLowerCase().includes('localhost'));
    console.log('PASS detect + fallback blocked');
}

async function testLocalSummary() {
    const ctx = boot();
    ctx._routes.push({
        match: '/api/chat',
        status: 200,
        body: {
            message: {
                content: JSON.stringify({
                    thesis: 'Copper demand is tied to grid buildout.',
                    pillars: [{ title: 'Grid', desc: 'Power interconnects remain the constraint.', metric: 'Source-grounded', confidence: 'Local inference' }]
                })
            }
        }
    });
    ctx.CortexLocalAI.saveConfig({
        enabled: true,
        endpoint: 'http://localhost:11434',
        model: 'gpt-oss:20b',
        allowOpenRouterFallback: true
    });
    const summary = await ctx.CortexLocalAI.summarizeStructured('radar', 'Copper', [{ title: 'Wire', snippet: 'demand', url: 'https://example.com' }]);
    assert.strictEqual(summary.success, true);
    assert.strictEqual(summary.via, 'local');
    assert.strictEqual(summary.parsed.thesis, 'Copper demand is tied to grid buildout.');
    assert.strictEqual(summary.parsed.pillars.length, 1);
    assert.ok(!ctx._calls.some((c) => String(c.url).includes('openrouter.ai')));
    console.log('PASS local summary');
}

function testDeviceKey() {
    const ctx = boot();
    const gate = ctx.CortexDeviceKey;
    assert.strictEqual(gate.looksLikeProviderKey(''), false);
    assert.strictEqual(gate.looksLikeProviderKey('sk-or-v1-short'), false);
    assert.strictEqual(gate.looksLikeProviderKey('not-a-key-but-long-enough-string'), false);
    const sampleKey = ['sk', 'or', 'v1', 'abcdef1234567890abcd'].join('-');
    assert.strictEqual(gate.looksLikeProviderKey(sampleKey), true);
    assert.strictEqual(gate.readConfiguredDeviceKey(['', 'free-tier', sampleKey]), sampleKey);
    assert.strictEqual(gate.readConfiguredDeviceKey([null, 'unlocked']), '');
    console.log('PASS device key gate');
}

(async () => {
    testModelChoice();
    testDeviceKey();
    await testDetectAndNoFallback();
    await testLocalSummary();
    console.log('ALL LOCAL AI CHECKS PASSED');
})().catch((err) => {
    console.error(err);
    process.exit(1);
});
