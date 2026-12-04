import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";

const SCRIPT = readFileSync(
  join(__dirname, "../../scripts/scrub-security-leakage.sh"),
  "utf8",
);
const ACCOUNT = ["987654", "320198"].join("");
const DEVELOPER_PATH = ["", "Users", "scrub-fixture", "project"].join("/");

function runFixture(source: string, generated: boolean): ReturnType<typeof spawnSync> {
  const root = mkdtempSync(join(tmpdir(), "security-scrub-archive-"));
  try {
    mkdirSync(join(root, "scripts"), { recursive: true });
    writeFileSync(join(root, "scripts/scrub-security-leakage.sh"), SCRIPT);
    mkdirSync(join(root, "packages/source"), { recursive: true });
    writeFileSync(join(root, "packages/source/config.txt"), source);
    if (generated) {
      for (const directory of [
        "dist",
        "node_modules/dependency",
        "packages/nested/dist",
        "packages/nested/node_modules/dependency",
      ]) {
        mkdirSync(join(root, directory), { recursive: true });
        writeFileSync(
          join(root, directory, "generated.txt"),
          `${ACCOUNT}\n${DEVELOPER_PATH}\n`,
        );
      }
    }
    return spawnSync("bash", [join(root, "scripts/scrub-security-leakage.sh")], {
      cwd: root,
      encoding: "utf8",
      env: {
        ...process.env,
        GIT_DIR: undefined,
        GIT_WORK_TREE: undefined,
        GIT_CEILING_DIRECTORIES: dirname(root),
        SCRUB_EXTRA_PATTERNS_FILE: join(root, ".fixture-empty-deny-list"),
      },
      timeout: 10_000,
    });
  } finally {
    rmSync(root, { recursive: true, force: true });
  }
}

describe("Security scrubber in a Git-free source archive", () => {
  it("prunes root and nested generated directories before testing file entries", () => {
    const result = runFixture("safe source\n", true);
    expect(result.status).toBe(0);
    expect(result.stdout).toContain("[OK]");
    expect(result.stderr).toBe("");
  });

  it("still rejects an AWS account ID in real nested source", () => {
    const result = runFixture(`${ACCOUNT}\n`, true);
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("Unexpected 12-digit AWS account IDs");
    expect(result.stdout).toContain(ACCOUNT);
  });

  // A lock file holds one SHA-256 digest per package, and a digest can hold twelve
  // decimal digits in a row. The digest below does: it is the account ID above with
  // hexadecimal letters around it, which no real digest needs to be.
  const DIGEST = ["9f2c4e8a1b7d", ACCOUNT, "c3e5a7b9d1f2e4a6c8b0d2f4e6a8c0b2d4f6e8a0"].join("");

  it("does not take twelve digits of a digest or of a 40-digit number for an account ID", () => {
    expect(DIGEST).toMatch(/^[0-9a-f]{64}$/);
    const result = runFixture(
      `package==1.0 --hash=sha256:${DIGEST}\n{"huge": ${"1234567890".repeat(4)}}\n`,
      false,
    );
    expect(result.stdout).toContain("[OK]");
    expect(result.status).toBe(0);
  });

  it("still rejects an AWS account ID on the same line as a digest", () => {
    const result = runFixture(`sha256:${DIGEST} arn:aws:iam::${ACCOUNT}:root\n`, false);
    expect(result.status).toBe(1);
    expect(result.stdout).toContain(ACCOUNT);
  });

  it.each([
    ["hexadecimal letters", `abc${ACCOUNT}def`],
    ["other letters", `acct${ACCOUNT}prod`],
    ["one more digit", `${ACCOUNT}7`],
    ["a hexadecimal run one character short of a digest", `${"a".repeat(19)}${ACCOUNT}`],
  ])("still rejects an AWS account ID glued to %s", (_what, source) => {
    const result = runFixture(`${source}\n`, false);
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("Unexpected 12-digit AWS account IDs");
    expect(result.stdout).toContain(ACCOUNT);
  });

  it("still rejects a developer home path in real nested source", () => {
    const result = runFixture(`${DEVELOPER_PATH}\n`, true);
    expect(result.status).toBe(1);
    expect(result.stdout).toContain("packages/source/config.txt");
    expect(result.stdout).toContain("[LEAKAGE]");
  });
});
