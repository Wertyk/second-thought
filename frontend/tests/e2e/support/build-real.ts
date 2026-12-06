import { execFileSync } from "node:child_process";
import { projectRoot } from "./real-server";

export default function buildFrontend() {
  execFileSync("make", ["frontend-build"], {
    cwd: projectRoot,
    stdio: "inherit",
  });
}
