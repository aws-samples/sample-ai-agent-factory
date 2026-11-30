// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0
//
// Writes src/api/wireFixtures.ts from the API's own answers in ../api/tests/fixtures/wire.
//
// The API's suite holds those files equal to what the application answers for the security
// posture, data access, posture sources and shared accounts reads. This script copies them, word
// for word, into one TypeScript module in which each answer carries the type the front end
// reads it as. The compiler then refuses a field the API sends and the front end does not
// declare, and the view tests run on what the API really sends.
//
// Run it from this folder after the API's files changed, then run the type check and the tests:
//
//   node scripts/sync-wire-fixtures.mjs
//
// It reads and writes files of this repository only. It makes no request.
import { readFileSync, readdirSync, writeFileSync } from 'node:fs';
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
