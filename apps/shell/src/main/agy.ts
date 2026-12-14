import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export function agyArgs(project: string, env: NodeJS.ProcessEnv = process.env): string[] {
  const configHome = env.XDG_CONFIG_HOME || path.join(os.homedir(), ".config");
  const file = path.join(configHome, "datum", "agy-projects.json");
  if (!fs.existsSync(file)) throw new Error(`Настройте SSH-проект в ${file}`);

  const projects = JSON.parse(fs.readFileSync(file, "utf-8")) as Record<string, unknown>;
  const entry = projects?.[project];
  if (!entry || typeof entry !== "object") {
    throw new Error(`Для этого проекта нет связи с Gemini в ${file}`);
  }
  const { host, directory, model } = entry as Record<string, unknown>;
  if (
    typeof host !== "string" || !/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(host) ||
    typeof directory !== "string" || !/^\/(?:[a-zA-Z0-9._-]+\/)*[a-zA-Z0-9._-]+$/.test(directory) ||
    path.posix.normalize(directory) !== directory ||
    typeof model !== "string" || !/^gemini-[a-z0-9-]+$/.test(model)
  ) {
    throw new Error(`Проверьте host, directory и model для проекта в ${file}`);
  }

  const remote = `sudo -n /usr/local/sbin/agy-shell -c 'cd -- ${directory} && exec agy --model ${model}'`;
  return [
    "-tt", "-S", "none", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10",
    "-o", "ClearAllForwardings=yes", "-a", "-x", "--", host, remote,
  ];
}
