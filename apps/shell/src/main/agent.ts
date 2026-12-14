/**
 * Терминал с системным Codex или Claude Code. MCP подключается к серверу
 * открытого проекта через временный файл рукопожатия.
 */
import { spawn as ptySpawn, type IPty } from "node-pty";
import { randomUUID } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { pythonExe } from "./paths";
import { Backlog } from "./backlog";
import { agentArgs, codexArgs } from "./plugin";
import { agyArgs } from "./agy";

export type AgentProvider = "claude" | "codex" | "agy";

export interface AgentEndpoint {
  port: number;
  token: string;
  project: string;
}

/** Куда класть временные файлы сеанса: как у Python-стороны. */
function runtimeDir(): string {
  const base = process.env.XDG_RUNTIME_DIR || os.tmpdir();
  const dir = path.join(base, "datum");
  fs.mkdirSync(dir, { recursive: true, mode: 0o700 });
  return dir;
}

/** Найти системный `claude`. Свой мы не носим и не подменяем. */
function findAgent(provider: Exclude<AgentProvider, "agy">): string | null {
  const explicit = provider === "codex" ? process.env.DATUM_CODEX : process.env.DATUM_CLAUDE;
  if (explicit) return fs.existsSync(explicit) ? explicit : null;
  const candidates = [
    ...(process.env.PATH ?? "").split(path.delimiter).filter(Boolean).map((dir) => path.join(dir, provider)),
    path.join(os.homedir(), ".local", "bin", provider),
    path.join("/opt/homebrew/bin", provider),
    path.join("/usr/local/bin", provider),
    path.join("/usr/bin", provider),
  ];
  if (provider === "codex" && process.platform === "darwin") {
    const contents = "ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex";
    candidates.push(path.join("/Applications", contents), path.join(os.homedir(), "Applications", contents));
  }
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }
  return null;
}

export const findClaude = (): string | null => findAgent("claude");

export type StartResult = { ok: true; backlog?: string } | { ok: false; error: string };

export class Agent {
  private pty: IPty | null = null;
  private files: string[] = [];
  private provider: AgentProvider = "claude";
  private readonly backlog = new Backlog();
  /** Когда запущен нынешний `claude`, мс; 0 — не запущен. */
  private started = 0;

  get running(): boolean {
    return this.pty !== null;
  }

  get activeProvider(): AgentProvider | null {
    return this.pty ? this.provider : null;
  }

  /** Время запуска идущего `claude` — чтобы не принять прошлую сессию за эту. */
  get startedAt(): number {
    return this.pty ? this.started : 0;
  }

  /**
   * Файлы сеанса: рукопожатие для MCP-клиента и конфиг для `claude`.
   *
   * Токен кладётся в ФАЙЛ с правами 0600, а не в окружение: окружение видно в
   * /proc/<pid>/environ любому процессу пользователя. В окружении — только
   * путь.
   */
  private prepare(endpoint: AgentEndpoint, provider: AgentProvider) {
    if (provider === "agy") {
      return { ok: true as const, args: agyArgs(endpoint.project) };
    }
    const dir = runtimeDir();
    const tag = randomUUID();

    const handshake = path.join(dir, `agent-${tag}.json`);
    fs.writeFileSync(
      handshake,
      JSON.stringify({ port: endpoint.port, token: endpoint.token,
                       pid: process.pid, project: endpoint.project }),
      { mode: 0o600, flag: "wx" },
    );
    this.files = [handshake];
    if (provider === "codex") {
      return { ok: true as const, args: codexArgs(endpoint.project, handshake) };
    }
    const config = path.join(dir, `mcp-${tag}.json`);
    fs.writeFileSync(
      config,
      JSON.stringify(
        {
          mcpServers: {
            datum: {
              command: pythonExe,
              args: ["-m", "datum.cli", "mcp", "--stdio"],
              env: { DATUM_HANDSHAKE: handshake },
            },
          },
        },
        null,
        2,
      ),
      { mode: 0o600, flag: "wx" },
    );

    this.files.push(config);
    return agentArgs(config);
  }

  start(
    endpoint: AgentEndpoint,
    size: { cols: number; rows: number },
    onData: (chunk: string) => void,
    onExit: (code: number) => void,
    provider: AgentProvider = "claude",
  ): StartResult {
    // Уже работает — окно перезагрузилось (упал процесс отрисовки): отдаём
    // хвост вывода, и страница показывает экран как был. Данные дальше идут
    // тем же каналом ПОСЛЕ этого ответа, так что хвост и поток не расходятся.
    if (this.pty) {
      this.resize(size.cols, size.rows);
      return { ok: true, backlog: this.backlog.text() };
    }

    const executable = provider === "agy" ? "/usr/bin/ssh" : findAgent(provider);
    if (!executable) {
      const variable = provider === "codex" ? "DATUM_CODEX" : "DATUM_CLAUDE";
      return {
        ok: false,
        error: `Команда ${provider} не найдена. Установите её или задайте путь через ${variable}.`,
      };
    }

    const proxy = process.env.DATUM_PROXY;
    const env: Record<string, string> = {
      ...(process.env as Record<string, string>),
      TERM: "xterm-256color",
      ...(proxy ? { HTTP_PROXY: proxy, HTTPS_PROXY: proxy, http_proxy: proxy, https_proxy: proxy } : {}),
      NO_PROXY: [process.env.NO_PROXY, "127.0.0.1", "localhost", "::1"].filter(Boolean).join(","),
      no_proxy: [process.env.no_proxy, "127.0.0.1", "localhost", "::1"].filter(Boolean).join(","),
    };
    delete env.DATUM_HANDSHAKE;   // его получает только MCP-клиент, из конфига
    delete env.CODEX_THREAD_ID;
    delete env.CODEX_CI;

    // Метки сессии, ЗАПУСТИВШЕЙ Datum. Если Datum открыт из другого Claude
    // Code, встроенный агент унаследовал бы их и счёл себя потомком чужой
    // сессии: делил бы сокет обмена сообщениями и токен, а запись истории
    // отключалась бы с предупреждением про CLAUDE_CODE_CHILD_SESSION.
    //
    // Это именно дескрипторы сеанса, а не настройка: настройки Claude Code
    // живут в ~/.claude/settings.json, и их это не касается. Пользовательские
    // ANTHROPIC_* под правило не попадают и наследуются как прежде.
    for (const name of Object.keys(env)) {
      if (name.startsWith("CLAUDE_CODE_") ||
          name === "CLAUDECODE" ||
          name === "CLAUDE_PID" ||
          name === "CLAUDE_EFFORT" ||
          name === "CLAUDE_BRIDGE_SESSION") {
        delete env[name];
      }
    }

    let pty: IPty;
    try {
      const launch = this.prepare(endpoint, provider);
      if (!launch.ok) {
        this.cleanup();
        return launch;
      }
      pty = ptySpawn(executable, launch.args, {
        name: "xterm-256color",
        cols: Math.max(20, size.cols),
        rows: Math.max(5, size.rows),
        // cwd — каталог проекта, поэтому Read/Edit/Grep у агента естественно
        // попадают в parts/, params/ и NOTES.md.
        cwd: endpoint.project,
        env,
      });
    } catch (e) {
      this.cleanup();
      return { ok: false, error: e instanceof Error ? e.message : String(e) };
    }
    this.pty = pty;
    this.provider = provider;
    this.started = Date.now();

    // Обработчики привязаны к СВОЕМУ процессу и своим файлам (идея из Kadr).
    // `stop` не ждёт смерти процесса: убитый claude может выйти уже после
    // того, как запущен следующий, — и прежде его onExit обнулял ссылку на
    // НОВЫЙ процесс (тот оставался без управления), стирал его файлы и
    // сообщал окну «агент вышел», а его поздний вывод ложился в чужой экран.
    const files = [...this.files];
    this.backlog.clear();
    pty.onData((chunk) => {
      if (this.pty !== pty) return;
      this.backlog.push(chunk);
      onData(chunk);
    });
    pty.onExit(({ exitCode }) => {
      removeFiles(files);
      if (this.pty === pty) {
        this.pty = null;
        this.files = [];
        onExit(exitCode);
      }
    });
    return { ok: true };
  }

  write(data: string): void {
    this.pty?.write(data);
  }

  resize(cols: number, rows: number): void {
    try {
      this.pty?.resize(Math.max(20, cols), Math.max(5, rows));
    } catch {
      /* терминал мог уже закрыться — не беда */
    }
  }

  stop(): void {
    const pty = this.pty;
    this.pty = null;
    try {
      pty?.kill();
    } catch {
      /* уже мёртв */
    }
    this.cleanup();
  }

  private cleanup(): void {
    removeFiles(this.files);
    this.files = [];
  }
}

/** Удалить файлы сеанса; не вышло — пусть останутся, чем уронить выход. */
function removeFiles(files: string[]): void {
  for (const file of files) {
    try {
      fs.rmSync(file, { force: true });
    } catch {
      /* пусть останется */
    }
  }
}
