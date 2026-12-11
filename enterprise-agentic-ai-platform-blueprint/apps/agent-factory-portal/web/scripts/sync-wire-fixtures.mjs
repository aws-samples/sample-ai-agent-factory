// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
//
// Writes src/api/wireFixtures.ts from the API's own answers in ../api/tests/fixtures/wire, and
// src/api/costWireFixtures.ts from those in ../api/tests/fixtures/wire-cost.
//
// The API's suite holds those files equal to what the application answers: in the first
// folder for the security posture, data access, posture sources and shared accounts reads, in
// the second for the two billed cost reads. This script copies them, word for word, into
// TypeScript modules in which each answer carries the type the front end reads it as. The
// compiler then refuses a field the API sends and the front end does not declare, and the
// view tests run on what the API really sends.
//
// Run it from this folder after the API's files changed, then run the type check and the tests:
//
//   node scripts/sync-wire-fixtures.mjs
//
// It reads and writes files of this repository only. It makes no request.
import { existsSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const source = join(here, '..', '..', 'api', 'tests', 'fixtures', 'wire');
const target = join(here, '..', 'src', 'api', 'wireFixtures.ts');

// file name -> the constant it becomes, and the type the front end reads the answer as. A file
// the API adds is added here, with its type; the script stops when it finds one it does not know.
const FILES = [
  ['agent-posture.detail.json', 'AGENT_POSTURE_DETAIL', 'AgentPosture'],
  ['agent-posture.no-detail.json', 'AGENT_POSTURE_NO_DETAIL', 'AgentPosture'],
  ['agent-data-access.detail.json', 'AGENT_DATA_ACCESS_DETAIL', 'AgentDataAccess'],
  ['agent-data-access.no-detail.json', 'AGENT_DATA_ACCESS_NO_DETAIL', 'AgentDataAccess'],
  ['agent-data-access.not-registered.json', 'AGENT_DATA_ACCESS_NOT_REGISTERED', 'AgentDataAccess'],
  ['agent-data-access.not-readable.json', 'AGENT_DATA_ACCESS_NOT_READABLE', 'AgentDataAccess'],
  ['fleet-posture.fleet-reader.json', 'FLEET_POSTURE_FLEET_READER', 'FleetPosture'],
  ['fleet-posture.one-tenant.json', 'FLEET_POSTURE_ONE_TENANT', 'FleetPosture'],
  ['fleet-shared-accounts.fleet-reader.json', 'FLEET_SHARED_ACCOUNTS_FLEET_READER', 'SharedAccount[]'],
];

const present = readdirSync(source).filter((name) => name.endsWith('.json')).sort();
const known = FILES.map(([name]) => name).sort();
if (JSON.stringify(present) !== JSON.stringify(known)) {
  console.error(`The files in ${source} are not the ones this script knows.\n  there: ${present.join(', ')}\n  known: ${known.join(', ')}`);
  process.exit(1);
}

const header = `// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentDataAccess, AgentPosture, FleetPosture, SharedAccount } from './client';

/**
 * Answers of the API itself for the four posture reads, for the tests of the views that show
 * them. Test data: nothing the portal ships imports this module.
 *
 * Written by \`scripts/sync-wire-fixtures.mjs\` from \`../api/tests/fixtures/wire/*.json\`, which the
 * API's own suite holds equal to what the application answers on its test fleet. Do not edit it
 * by hand: run the script again. Each answer carries the type the front end reads it as, so the
 * compiler refuses a field the API sends that the type does not declare. The account ids are
 * placeholders, and every time is the one value the API's files hold in place of a time.
 */
`;

const constants = FILES.map(([name, constant, type]) => {
  const answer = JSON.parse(readFileSync(join(source, name), 'utf8'));
  return `/** \`${name}\` */\nexport const ${constant}: ${type} = ${JSON.stringify(answer, null, 2)};\n`;
});

const index = `/** Each answer under the name of the API's file it was copied from. */
export const WIRE_FIXTURES: Record<string, unknown> = {
${FILES.map(([name, constant]) => `  '${name}': ${constant},`).join('\n')}
};
`;

writeFileSync(target, `${header}\n${constants.join('\n')}\n${index}`);
console.log(`Wrote ${FILES.length} answers to ${target}`);

// --- the two billed cost reads ----------------------------------------------------------------

const costSource = join(here, '..', '..', 'api', 'tests', 'fixtures', 'wire-cost');
const costTarget = join(here, '..', 'src', 'api', 'costWireFixtures.ts');

// A file of this folder is known by how its name begins: the read it answers, then the state
// the answer is in. A file the API adds for a further state needs nothing here. One that
// answers another read stops the script.
const COST_KINDS = [
  ['cost-summary.', 'CostSummary'],
  ['agent-cost.', 'AgentCost'],
];

if (!existsSync(costSource)) {
  // An API tree without billed cost: the module is left as it is.
  console.log(`No ${costSource}: ${costTarget} is left as it is`);
} else {
  const costFiles = readdirSync(costSource).filter((name) => name.endsWith('.json')).sort();
  const strangers = costFiles.filter((name) => !COST_KINDS.some(([prefix]) => name.startsWith(prefix)));
  if (costFiles.length === 0 || strangers.length > 0) {
    console.error(`The files in ${costSource} are not the ones this script knows.\n  there: ${costFiles.join(', ')}\n  not known: ${strangers.join(', ')}`);
    process.exit(1);
  }
  const named = costFiles.map((name) => {
    const type = COST_KINDS.find(([prefix]) => name.startsWith(prefix))[1];
    // `cost-summary.tags-not-active.json` becomes COST_SUMMARY_TAGS_NOT_ACTIVE.
    const constant = name.replace(/\.json$/, '').replace(/[^A-Za-z0-9]+/g, '_').toUpperCase();
    return [name, constant, type];
  });

  const costHeader = `// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
import type { AgentCost, CostSummary } from './client';

/**
 * Answers of the API itself for the two billed cost reads, in the states a screen has to draw,
 * for the tests of the views that show them. Test data: nothing the portal ships imports this
 * module.
 *
 * Written by \`scripts/sync-wire-fixtures.mjs\` from \`../api/tests/fixtures/wire-cost/*.json\`,
 * which the API's own suite holds equal to what the application answers on its test fleet. Do
 * not edit it by hand: run the script again. Each answer carries the type the front end reads
 * it as, so the compiler refuses a field the API sends that the type does not declare. The
 * account ids are masked as the API masks them, and the amounts are those of its test fleet.
 */
`;

  const costConstants = named.map(([name, constant, type]) => {
    const answer = JSON.parse(readFileSync(join(costSource, name), 'utf8'));
    return `/** \`${name}\` */\nexport const ${constant}: ${type} = ${JSON.stringify(answer, null, 2)};\n`;
  });

  const kindIndex = ([prefix, type], title) => `/** ${title}, each under the name of the API's file it was copied from. */
export const ${type === 'CostSummary' ? 'COST_SUMMARY_FIXTURES' : 'AGENT_COST_FIXTURES'}: Record<string, ${type}> = {
${named.filter(([name]) => name.startsWith(prefix)).map(([name, constant]) => `  '${name}': ${constant},`).join('\n')}
};
`;

  writeFileSync(
    costTarget,
    `${costHeader}\n${costConstants.join('\n')}\n${kindIndex(COST_KINDS[0], 'The answers of the cost overview')}\n${kindIndex(COST_KINDS[1], 'The answers of the billed cost of one agent')}`,
  );
  console.log(`Wrote ${named.length} answers to ${costTarget}`);
}
