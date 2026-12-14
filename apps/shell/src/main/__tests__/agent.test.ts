/**
 * Терминал агента: поздний выход ОСТАНОВЛЕННОГО claude не трогает новый.
 *
 * `stop` не ждёт смерти процесса. Прежде его onExit, пришедший после запуска
 * следующего, обнулял ссылку на НОВЫЙ процесс (тот оставался без управления),
 * стирал его файлы сеанса и говорил окну «агент вышел»; поздний вывод
 * старого ложился в новый экран. Идея проверки — из Kadr.
 */
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

interface FakePty {
  pid: number;
  args: string[];
  data: (chunk: string) => void;
  exit: (code: number) => void;
  killed: boolean;
}
const spawned: FakePty[] = [];

vi.mock("node-pty", () => ({
  spawn: (_file: string, args: string[]) => {
    const fake: FakePty = { pid: 1000 + spawned.length, args, data: () => {}, exit: () => {}, killed: false };
    spawned.push(fake);
    return {
      pid: fake.pid,
      onData: (cb: (chunk: string) => void) => { fake.data = cb; },
      onExit: (cb: (e: { exitCode: number }) => void) => { fake.exit = (code) => cb({ exitCode: code }); },
      write: () => {},
      resize: () => {},
      kill: () => { fake.killed = true; },
    };
  },
}));

const { Agent } = await import("../agent");

const endpoint = { port: 1, token: "t", project: "/tmp" };
const size = { cols: 80, rows: 24 };
let runtime = "";
const saved = { ...process.env };

beforeEach(() => {
  spawned.length = 0;
  runtime = fs.mkdtempSync(path.join(os.tmpdir(), "datum-agent-"));
  process.env.XDG_RUNTIME_DIR = runtime;
  process.env.DATUM_CLAUDE = "/bin/sh";               // существует; не запускается
});
afterEach(() => {
  process.env = { ...saved };
  fs.rmSync(runtime, { recursive: true, force: true });
});

const sessionFiles = () => fs.readdirSync(path.join(runtime, "datum"));

describe("агент", () => {
  it("передаёт Codex модель, усилие и путь к MCP без токена в аргументах", () => {
    process.env.DATUM_CODEX = "/bin/sh";
    process.env.DATUM_CODEX_MODEL = "gpt-6.2-sol";
    process.env.DATUM_CODEX_EFFORT = "xhigh";
    const agent = new Agent();
    expect(agent.start({ ...endpoint, token: "test-secret" }, size, () => {}, () => {}, "codex").ok)
      .toBe(true);
    expect(agent.activeProvider).toBe("codex");
    const [{ args }] = spawned;
    expect(args).toContain("gpt-6.2-sol");
    expect(args).toContain('model_reasoning_effort="xhigh"');
    const [handshake] = sessionFiles();
    expect(args.join(" ")).toContain(handshake);
    expect(args.join(" ")).not.toContain("test-secret");
    expect(fs.statSync(path.join(runtime, "datum", handshake)).mode & 0o777).toBe(0o600);
    agent.stop();
    expect(sessionFiles()).toEqual([]);
  });

  it("запускает Gemini только для привязанной копии проекта и без проброса SSH", () => {
    process.env.XDG_CONFIG_HOME = runtime;
    const config = path.join(runtime, "datum");
    fs.mkdirSync(config);
    fs.writeFileSync(path.join(config, "agy-projects.json"), JSON.stringify({
      [endpoint.project]: { host: "server", directory: "/home/agy/work/furniture", model: "gemini-4-carbon-high" },
      "/tmp/invalid": { host: "-F", directory: "/home/agy/work/furniture", model: "gemini-4-carbon-high" },
    }));
    const agent = new Agent();
    for (const project of ["/tmp/other", "/tmp/invalid"]) {
      expect(agent.start({ ...endpoint, project }, size, () => {}, () => {}, "agy").ok).toBe(false);
    }
    expect(spawned).toHaveLength(0);
    expect(agent.start({ ...endpoint, token: "test-secret" }, size, () => {}, () => {}, "agy").ok).toBe(true);
    expect(agent.activeProvider).toBe("agy");
    const [{ args }] = spawned;
    expect(args).toContain("ClearAllForwardings=yes");
    expect(args).toContain("-a");
    expect(args.at(-1)).toContain("cd -- /home/agy/work/furniture && exec agy --model gemini-4-carbon-high");
    expect(args.join(" ")).not.toContain("test-secret");
    expect(sessionFiles()).toEqual(["agy-projects.json"]);
  });

  it("поздний выход остановленного claude не трогает новый", () => {
    const agent = new Agent();
    const exits: number[] = [];
    const screen: string[] = [];
    expect(agent.start(endpoint, size, (c) => screen.push(c), (c) => exits.push(c)).ok).toBe(true);
    const [first] = spawned;

    agent.stop();                                     // убит, но ещё не вышел
    expect(first.killed).toBe(true);
    expect(agent.start(endpoint, size, (c) => screen.push(c), (c) => exits.push(c)).ok).toBe(true);
    const second = spawned[1];
    const files = sessionFiles();
    expect(files.length).toBe(2);                     // рукопожатие и конфиг нового

    first.data("поздний вывод старого");
    first.exit(129);

    expect(agent.running).toBe(true);                 // новый по-прежнему под управлением
    expect(exits).toEqual([]);                        // окну не сказано «вышел»
    expect(screen).toEqual([]);                       // чужой вывод не лёг на экран
    expect(sessionFiles()).toEqual(files);            // файлы нового целы

    second.data("свой вывод");
    second.exit(0);
    expect(screen).toEqual(["свой вывод"]);
    expect(exits).toEqual([0]);
    expect(agent.running).toBe(false);
    expect(sessionFiles()).toEqual([]);               // свои файлы убраны при выходе
  });

  it("обычный выход по-прежнему доходит до окна и убирает файлы", () => {
    const agent = new Agent();
    const exits: number[] = [];
    agent.start(endpoint, size, () => {}, (c) => exits.push(c));
    expect(sessionFiles().length).toBe(2);
    spawned[0].exit(3);
    expect(exits).toEqual([3]);
    expect(agent.running).toBe(false);
    expect(sessionFiles()).toEqual([]);
  });

  it("повторный запуск при живом процессе отдаёт хвост, а не второй процесс", () => {
    const agent = new Agent();
    agent.start(endpoint, size, () => {}, () => {});
    spawned[0].data("экран до перезагрузки окна");
    const again = agent.start(endpoint, size, () => {}, () => {});
    expect(spawned.length).toBe(1);
    expect(again).toEqual({ ok: true, backlog: "экран до перезагрузки окна" });
  });
});
