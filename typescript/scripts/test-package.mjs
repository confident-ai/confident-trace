import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import {
  cp,
  mkdir,
  mkdtemp,
  readFile,
  readdir,
  rm,
  writeFile,
} from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = fileURLToPath(new URL('../', import.meta.url));
const temporary = await mkdtemp(join(tmpdir(), 'confident-trace-package-'));
const run = (command, args, cwd = temporary) =>
  execFileSync(command, args, {
    cwd,
    stdio: 'pipe',
    env: {
      ...Object.fromEntries(
        Object.entries(process.env).filter(
          ([key]) => !key.startsWith('OTEL_') && !key.startsWith('CONFIDENT_'),
        ),
      ),
      npm_config_update_notifier: 'false',
      OTEL_SDK_DISABLED: 'false',
      ...(command === 'npm'
        ? { npm_config_cache: join(temporary, 'npm-cache') }
        : {}),
    },
  });
try {
  const [packed] = JSON.parse(
    run(
      'npm',
      ['pack', '--ignore-scripts', '--json', '--pack-destination', temporary],
      root,
    ).toString(),
  );
  const archive = join(temporary, packed.filename);
  const packageFiles = packed.files.map((file) => file.path);
  assert(packageFiles.includes('LICENSE'));
  assert(
    packageFiles.every(
      (path) =>
        ['package.json', 'README.md', 'LICENSE'].includes(path) ||
        path.startsWith('dist/'),
    ),
  );
  const metadata = JSON.parse(
    await readFile(join(root, 'package.json'), 'utf8'),
  );
  const optionalPackages = new Set([
    ...Object.keys(
      JSON.parse(await readFile(join(root, 'src/auto/packages.json'), 'utf8')),
    ),
    ...Object.entries(metadata.peerDependenciesMeta)
      .filter(([, peer]) => peer.optional)
      .map(([name]) => name),
  ]);
  for (const name of optionalPackages)
    assert(!metadata.dependencies[name], `${name} must remain opt-in`);
  const dependencies = { 'confident-trace': `file:${archive}` };
  for (const name of [
    ...Object.keys(metadata.dependencies),
    '@opentelemetry/api',
    '@types/node',
    'typescript',
  ]) {
    dependencies[name] = JSON.parse(
      await readFile(join(root, 'node_modules', name, 'package.json'), 'utf8'),
    ).version;
  }
  await writeFile(
    join(temporary, 'package.json'),
    JSON.stringify({ private: true, type: 'module', dependencies }),
  );
  run('pnpm', [
    'install',
    '--prefer-offline',
    '--ignore-scripts',
    '--config.confirmModulesPurge=false',
  ]);
  const productionPackages = JSON.parse(
    run('pnpm', ['list', '--prod', '--depth', 'Infinity', '--json']).toString(),
  );
  const installedNames = new Set();
  function collectDependencies(packages) {
    for (const [name, info] of Object.entries(packages ?? {})) {
      installedNames.add(name);
      collectDependencies(info.dependencies);
      collectDependencies(info.optionalDependencies);
    }
  }
  collectDependencies(productionPackages[0].dependencies);
  assert(
    installedNames.has('@ai-sdk/otel'),
    'Vercel tracing bridge must be included',
  );
  assert(installedNames.has('ai'), 'The Vercel bridge requires AI SDK');
  for (const name of optionalPackages) {
    if (name !== 'ai')
      assert(!installedNames.has(name), `${name} leaked into the base install`);
  }
  await cp(
    join(root, 'tests/packaging/base-init.mjs'),
    join(temporary, 'base-init.mjs'),
  );
  for (const args of [
    ['base-init.mjs'],
    ['base-init.mjs', 'grpc'],
    ['--import', 'confident-trace/register', 'base-init.mjs'],
  ]) {
    process.stdout.write(run(process.execPath, args));
  }
  const installed = join(temporary, 'node_modules/confident-trace');
  assert.equal(
    await readFile(join(installed, 'LICENSE'), 'utf8'),
    await readFile(join(root, 'LICENSE'), 'utf8'),
  );
  for (const file of await readdir(join(installed, 'dist'))) {
    if (/\.(?:cjs|mjs|cts|mts)$/.test(file)) {
      const contents = await readFile(join(installed, 'dist', file), 'utf8');
      assert(!/["']@\//.test(contents), `Unresolved alias in ${file}`);
      assert(
        !contents.includes('__CONFIDENT_TRACE_VERSION__'),
        `Unresolved version in ${file}`,
      );
    }
  }
  await cp(
    join(root, 'tests/packaging/consumer.mjs'),
    join(temporary, 'consumer.mjs'),
  );
  process.stdout.write(
    execFileSync(process.execPath, ['consumer.mjs'], {
      cwd: temporary,
      env: { ...process.env, EXPECTED_PACKAGE_VERSION: metadata.version },
    }),
  );
  const source = await readFile(join(root, 'tests/types/consumer.mts'), 'utf8');
  await writeFile(join(temporary, 'consumer.mts'), source);
  await writeFile(join(temporary, 'consumer.cts'), source);
  for (const mode of ['NodeNext', 'Bundler']) {
    const config = {
      compilerOptions: {
        target: 'ES2022',
        module: mode === 'Bundler' ? 'ESNext' : 'NodeNext',
        moduleResolution: mode,
        strict: true,
        exactOptionalPropertyTypes: true,
        noEmit: true,
        skipLibCheck: false,
      },
      files:
        mode === 'Bundler'
          ? ['consumer.mts']
          : ['consumer.mts', 'consumer.cts'],
    };
    await writeFile(join(temporary, 'tsconfig.json'), JSON.stringify(config));
    run(process.execPath, [
      join(temporary, 'node_modules/typescript/bin/tsc'),
      '--project',
      'tsconfig.json',
    ]);
  }
  console.log(
    'Packed licenses, exports, aliases, and NodeNext/Bundler declarations passed',
  );
  const unsupportedSdk = join(temporary, 'unsupported-sdk');
  await mkdir(unsupportedSdk);
  await writeFile(
    join(unsupportedSdk, 'package.json'),
    JSON.stringify({
      private: true,
      dependencies: {
        'confident-trace': `file:${archive}`,
        '@modelcontextprotocol/sdk': '1.25.0',
      },
    }),
  );
  run(
    'npm',
    ['install', '--package-lock-only', '--ignore-scripts', '--no-audit'],
    unsupportedSdk,
  );
  console.log('npm installs alongside an unsupported MCP SDK');
  await mkdir(join(temporary, 'scripts'), { recursive: true });

  // Exercise the actual tarball, not the workspace self-reference, with all SDKs.
  for (const name of [
    'openai',
    '@openrouter/sdk',
    'portkey-ai',
    '@anthropic-ai/sdk',
    '@google/genai',
    'langchain',
    '@langchain/core',
    '@langchain/langgraph',
    '@openai/agents',
    '@livekit/agents',
    '@livekit/agents-plugin-openai',
    '@google/adk',
    '@modelcontextprotocol/sdk',
    '@modelcontextprotocol/client',
    '@modelcontextprotocol/server',
    '@mastra/core',
    '@mastra/observability',
    'ai',
    '@ai-sdk/otel',
    'esbuild',
    'tsx',
    'protobufjs',
    '@langchain/openai',
    '@ai-sdk/openai',
  ]) {
    dependencies[name] = JSON.parse(
      await readFile(join(root, 'node_modules', name, 'package.json'), 'utf8'),
    ).version;
  }
  await writeFile(
    join(temporary, 'package.json'),
    JSON.stringify({ private: true, type: 'module', dependencies }),
  );
  run('pnpm', [
    'install',
    '--no-frozen-lockfile',
    '--prefer-offline',
    '--ignore-scripts',
    '--config.confirmModulesPurge=false',
  ]);
  await cp(
    join(root, 'tests/packaging/missing-bridges.mjs'),
    join(temporary, 'missing-bridges.mjs'),
  );
  process.stdout.write(run(process.execPath, ['missing-bridges.mjs']));
  for (const directory of [
    'tests/auto',
    'tests/support/proto',
    'examples/auto',
  ]) {
    await cp(join(root, directory), join(temporary, directory), {
      recursive: true,
    });
  }
  await cp(
    join(root, 'scripts/test-framework-loading.mjs'),
    join(temporary, 'scripts/test-framework-loading.mjs'),
  );
  for (const script of ['test-auto.mjs', 'test-auto-examples.mjs']) {
    await cp(join(root, 'scripts', script), join(temporary, 'scripts', script));
    process.stdout.write(
      run(process.execPath, [join(temporary, 'scripts', script)]),
    );
  }
} catch (error) {
  if (error.stdout) process.stderr.write(error.stdout);
  if (error.stderr) process.stderr.write(error.stderr);
  throw error;
} finally {
  await rm(temporary, { recursive: true, force: true });
}
