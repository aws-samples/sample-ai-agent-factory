/**
 * An App for conformance suites that leaves nothing behind.
 *
 * `new App()` writes its cloud assembly into a new directory under the
 * system's temporary directory when it is synthesized, and nothing removes
 * it. A portal stack stages about 20 MB of assets (the AWS CLI layer its
 * bucket deployment uses) and the portal suites synthesize well over a
 * hundred stacks, so one run used to leave some gigabytes behind, and
 * repeated runs filled a disk. A suite gets its App class from here instead:
 * every assembly is written under a directory the suite already owns and
 * removes when it ends. Test code only.
 *
 * Copyright Amazon.com, Inc. or its affiliates. All Rights Reserved.
 * SPDX-License-Identifier: MIT-0
 */
import * as fs from "fs";
import * as path from "path";
import { App, type AppProps } from "aws-cdk-lib";

/**
 * An App class whose instances write their cloud assembly into a directory
 * of their own under `directory`. The caller removes `directory`.
 */
export function appWritingUnder(directory: string): new (props?: AppProps) => App {
  return class ScratchApp extends App {
    constructor(props: AppProps = {}) {
      super({ outdir: fs.mkdtempSync(path.join(directory, "assembly-")), ...props });
    }
  };
}
