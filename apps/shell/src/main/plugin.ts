/**
 * Навык Datum для встроенного Claude Code — плагином, по `--plugin-dir`.
 *
 * Прежде навык лежал в `.claude/skills/` репозитория, и Claude Code находил
 * его, поднимаясь по родительским каталогам: у проектов ВНЕ репозитория
 * (пустой «Без названия» в ~/.local/share, любой свой проект) навыка не было —
 * агент знал инструменты, но не правила работы. Плагин из репозитория
 * подключается к каждому запуску, где бы ни лежал проект, и всегда той версии,
 * что у самого Datum: в проекты ничего не копируется, и копиям нечему устаревать.
 *
 * Навык без плагина агент не получает — это отказ запуска, а не молчание:
 * агент без правил работает, но работает хуже, и заметить это не по чему.
 *
 * Модуль без electron и node-pty — его берёт тест.
 */
import * as fs from "node:fs";
import * as path from "node:path";

import { pythonExe, repoRoot } from "./paths";

export const pluginDir = path.join(repoRoot, "plugin");

/** Навыки плагина — имена каталогов с SKILL.md. */
export function pluginSkills(dir: string = pluginDir): string[] {
  try {
    return fs.readdirSync(path.join(dir, "skills"))
      .filter((name) => fs.existsSync(path.join(dir, "skills", name, "SKILL.md")))
      .sort();
  } catch {
    return [];
  }
}

/** Аргументы `claude` для окна — или отказ, если плагина нет. */
export function agentArgs(config: string, dir: string = pluginDir, env = process.env): { ok: true; args: string[] } | { ok: false; error: string } {
  if (!fs.existsSync(path.join(dir, ".claude-plugin", "plugin.json")) || !pluginSkills(dir).includes("datum")) {
    return {
      ok: false,
      error: `нет плагина с навыком Datum: ${dir} (нужны .claude-plugin/plugin.json и skills/datum/SKILL.md) — ` +
        "без него агент не знал бы правил работы с проектом",
    };
  }
  const args = ["--mcp-config", config, "--plugin-dir", dir];
  if (env.DATUM_CLAUDE_MODEL) args.push("--model", env.DATUM_CLAUDE_MODEL);
  if (env.DATUM_CLAUDE_EFFORT) args.push("--effort", env.DATUM_CLAUDE_EFFORT);
  return { ok: true, args };
}

/** Overrides for this Codex process, including MCP for the open Datum project. */
export function codexArgs(project: string, handshake: string, env = process.env): string[] {
  const args = ["-C", project, "-s", "workspace-write"];
  const skill = path.join(pluginDir, "skills", "datum", "SKILL.md");
  const instructions = [
    "Ты работаешь в открытом проекте Datum. Прочитай руководство " + skill,
    "и релевантные файлы references рядом с ним. Используй MCP datum для сборки и проверок.",
    "Для дерева и металла объявляй размеры Stock из параметров проекта.",
    "Для каждой заготовки реши: режется сразу или по месту (Stock.on_site, что замерить на сборке).",
    "Проектируй сборку небольших изделий под одного человека с доступными ему инструментами.",
    "Укажи рабочее положение, опору и фиксацию каждой неудобной детали, переходы между подузлами и доступ шуруповёрта.",
    "Генерируй инструкцию через assembly_guide после проверки сборки и ведомости.",
  ].join(" ");
  const mcp = `{ command = ${JSON.stringify(pythonExe)}, args = ["-m", "datum.cli", "mcp", "--stdio"], `
    + `env = { DATUM_HANDSHAKE = ${JSON.stringify(handshake)}, DATUM_MCP_PROJECT_ONLY = "1" }, `
    + "enabled = true, required = true, startup_timeout_sec = 30, tool_timeout_sec = 1800, "
    // То же действие, что «Файл → Инструкция по сборке»: запись в output/guide
    // открытого проекта. Прочие операции используют политику самого Codex.
    + 'tools = { assembly_guide = { approval_mode = "approve" } } }';
  args.push("-c", `mcp_servers.datum=${mcp}`, "-c", `developer_instructions=${JSON.stringify(instructions)}`);
  if (env.DATUM_CODEX_MODEL) args.push("-m", env.DATUM_CODEX_MODEL);
  if (env.DATUM_CODEX_EFFORT) {
    args.push("-c", `model_reasoning_effort=${JSON.stringify(env.DATUM_CODEX_EFFORT)}`);
  }
  return args;
}
