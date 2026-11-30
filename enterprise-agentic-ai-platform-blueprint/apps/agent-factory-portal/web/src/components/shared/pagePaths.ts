// Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
// SPDX-License-Identifier: MIT-0

/**
 * The address of every page that is opened for one thing: an agent, a Tool Gateway, a
 * registration, a proposal. Each puts a value the portal did not choose into the path, and
 * each is written here and nowhere else.
 *
 * The application is one document. A host serves it for every address that is not a file, and
 * hosts tell a file by the last segment of the path: one that holds a dot (or ends in a dot
 * and a file extension) is asked of the bucket or the disk. A page address that looks like one
 * cannot be loaded again, bookmarked, opened from a link or returned to after a session has
 * ended. So an id goes into a path in a way no host can take for a file:
 *
 * - it is percent-encoded as one segment, so a slash, a question mark or a hash in it stays
 *   inside the segment;
 * - when it holds a dot, the address ends in a slash after it. The last segment of the path
 *   is then empty, which no host takes for a file, and the application reads the same id from
 *   the address with the slash and without it.
 *
 * A dot cannot be encoded away instead: a browser built on Chromium decodes `%2E` in a path
 * to a dot before it sends the request and in the address it shows (measured), so the host is
 * asked for the dot either way. The id of a proposal always holds dots
 * (`<tenant>.<agent id>.<serial>`); the ids of the other pages hold none today.
 *
 * Pure, so every form of id is unit tested against the routes the application declares
 * (`pagePaths.test.ts`).
 */

/**
 * The name of a file, as the blueprint's distribution reads the last segment of a path: a dot
 * that is not its first character and, after the last dot, one to sixteen letters and digits
 * to the end. The distribution answers such a path with a file when its bundle holds a file
 * of that kind, and with the application otherwise. The blueprint's conformance suite reads
 * this line and holds it equal to the distribution's own rule, so the line keeps its form.
 */
const FILE_NAME = /.\.[A-Za-z0-9]{1,16}$/;

/**
 * True when the last segment of a path (without a query) has the form of a file name, so that
 * the blueprint's distribution could take the path for a file. No address written here does:
 * an id that holds a dot is followed by a slash, which covers this rule and the wider one of
 * other hosts (any dot in the last segment). Writing an address does not need this function;
 * the tests of this file hold every address against it, as the rule of the distribution.
 */
export function endsLikeFile(path: string): boolean {
  return FILE_NAME.test(path.slice(path.lastIndexOf('/') + 1));
}

/** An id as one segment of a path. */
export function idSegment(id: string): string {
  return encodeURIComponent(id);
}

/**
 * The end of a page address whose last segment is an id: the segment, and a slash after it
 * when it holds a dot. See the head of this file.
 */
function lastSegment(id: string): string {
  const segment = idSegment(id);
  return segment.includes('.') ? `${segment}/` : segment;
}

/** An agent's page. `id` is an `Agent.id`. */
export const agentPath = (id: string): string => `/agents/${lastSegment(id)}`;

/** A Tool Gateway's page. `id` is a `McpServer.id`. */
export const toolGatewayPath = (id: string): string => `/tool-gateways/${lastSegment(id)}`;

/** The release evidence of one agent. `agentId` is an `Agent.id`. */
export const releaseEvidencePath = (agentId: string): string => `/release-evidence/${lastSegment(agentId)}`;

/** A section of the governance catalog. */
export const catalogPath = (section: string): string => `/catalog/${lastSegment(section)}`;

/** A registration's page. `recordId` is a Registry record id. */
export const registrationPath = (recordId: string): string => `/registrations/${lastSegment(recordId)}`;

/** The form that edits a registration. The id is not the last segment here. */
export const registrationEditPath = (recordId: string): string => `/registrations/${idSegment(recordId)}/edit`;

/** A proposal's page. `proposalId` is the API's id of the proposal, which holds dots. */
export const proposalPath = (proposalId: string): string => `/proposals/${lastSegment(proposalId)}`;
