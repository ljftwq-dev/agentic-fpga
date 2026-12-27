# agentic-fpga

**An agentic HLS pipeline that turns trading logic in C into verified FPGA circuits — no RTL expertise required.**

**让 AI 把 C 语言交易逻辑自动编译成可验证的 FPGA 电路 —— 无需任何硬件设计经验。**

[![Status](https://img.shields.io/badge/version-0.0.1-blue)]() [![License: MIT](https://img.shields.io/badge/License-MIT-yellow)](LICENSE) [![Bambu](https://img.shields.io/badge/HLS-Bambu%202024.10-orange)]() [![Verified](https://img.shields.io/badge/simulation-PASS-brightgreen)]()

---

## English

### Why

LLM-generated RTL fails mainly because models lack RTL-specific knowledge: on VerilogEval the original GPT-4 passed 43.5% of the human-written problems at pass@1 (60.0% on the machine-translated set), and a year later GPT-4 Turbo / GPT-4o reached about 59–63% on the specification-to-RTL task ([Liu et al. 2023](https://arxiv.org/abs/2309.07544), [Pinckney et al. 2024](https://arxiv.org/abs/2408.11053)). This project sidesteps that failure source entirely: **the LLM writes plain C, and open-source high-level synthesis ([Bambu](https://panda.dei.polimi.it)) compiles it into RTL**, which is then verified by simulation against a NumPy reference model.

The niche is empty: the LLM-verification school (AutoChip, RTLFixer, ...) all generate Verilog directly; the HLS school uses hand-written C with no agent in the loop. Nobody connects agentic iteration with HLS — for trading workloads, where every strategy / exchange protocol / latency budget is a *custom* design requirement, and manual RTL engineering is the bottleneck.

**Chips are a customization business. This repo builds the factory, not one chip.**

### Status — v0.0.1 (environment milestone, verified)

- [x] WSL2 + Ubuntu 26.04 toolchain: Bambu 2024.10 + Verilator 5.032 + cocotb 2.1.0 + Yosys 0.52, all open-source, zero license
- [x] Official example (CHStone/adpcm) full flow: **C → RTL (9,583 FFs) → Verilator co-simulation → PASS** (`testbench returned: 0`)
- [x] Generated circuits rendered with Yosys (see below — RTL-level schematics of the smoke kernel)
- [x] 2026-10-28: **ITCH 5.0 golden reference model** (`itch5/`) — zero-dep parser for all 24 message types + byte-exact builders + shadow order book + trade tape + sample-file stats and trace CLIs; 82 tests, seeded fuzz included. The head of NASDAQ's production sample `01302019.NASDAQ_ITCH50` (721,022 messages) replays with every book fault counter at 0. Foundation for the 0.2.x feed-handler phase ([ROADMAP v0.3](docs/ROADMAP-v0.3.md))

### What a generated circuit looks like

Yosys renders from the 0.0.1 bring-up of a smoke kernel (the committed one, `examples/kernel_smoke/kernel.c`, is `int kernel(int a, int b) { return a*b + 42; }`):

| Top-level module: start/done handshake | Datapath expanded: multiplier blocks, registers, controller state |
|---|---|
| ![](docs/images/gate_synth_circuit.png) | ![](docs/images/kernel_rtl_view.png) |

These are RTL-level views, not gate-level netlists. The adpcm benchmark is a different scale: about 45,000 lines of Verilog and 9,583 flip-flops in the verified run ([examples/chstone_adpcm.md](examples/chstone_adpcm.md)).

### ITCH 5.0 golden reference model (ready now)

Every hardware block gets a software twin it must match. `itch5/` is the twin for the upcoming FPGA feed handler & order book:

- `spec` — the 24 message lengths of the ITCH 5.0 spec, price and timestamp conventions (prices stay scaled integers, timestamps are nanoseconds since midnight)
- `parser` — decodes the 13 types the feed handler and book need (S R H A F E C X D U P Q B) and steps over the other 11 by length; every message carries its absolute byte offset. Reads a raw stream (`iter_messages`) and NASDAQ sample files, which are BinaryFILE: a 2-byte length in front of every message (`iter_binaryfile`)
- `builders` — the byte-exact inverse of the parser, used by the tests to pin the layout from both sides
- `book` — shadow order book built from A/F/E/C/X/D/U. Its fault rules are explicit — messages naming an unknown order are ignored, an Add onto a live reference replaces it, over-sized executes clamp, zero-share or zero-price orders are rejected — and each is counted (`unresolved`, `duplicates`, `clamped`, `rejected`); all four must stay 0 on a clean feed, and `strict=True` raises instead of counting
- `tape` — printed volume and turnover per symbol by the feed's own rules: `P` and `Q` are prints, `E` prints at the resting order's price, `C` only when it is printable (a non-printable one is already inside the later `Q` bulk print), `B` takes a print back out
- `stream` — the same decoder over an iterable of byte chunks, so sockets, pipes and `.gz` files work without a whole buffer
- `stats` — CLI histogram (plain files are memory-mapped, `.gz` files decompressed while parsing); `--book` replays the order flow and prints the book's fault counters, the crossed books and the trade tape
- `trace` — one canonical line per message, `<offset> <TYPE> key=value ...`, the file you diff the FPGA parser's output against

```bash
python tests/test_itch5.py                      # 82 tests, zero dependencies
python -m itch5.stats <sample.itch> --book      # histogram + order-book and trade-tape replay
python -m itch5.trace <sample.itch> --book > golden.txt
```

What the tests pin down: parser and builders against an executable copy of the spec's field tables; truncation, unknown-type and length-prefix errors for every message type; the chunked decoder against the buffer readers for every two-way split, byte by byte and under 300 random chunkings; the trade-tape rules message by message; seeded fuzz (1,000 builder round-trip streams parsed raw and with both length-prefix layouts, 300 random blobs through both readers, 500 random order flows with deliberate faults, compared message by message with an independent naive book).

Runs of `stats --book` on real files:

| file | messages | live orders | unresolved | duplicates | clamped | rejected | crossed | prints | volume |
|---|---|---|---|---|---|---|---|---|---|
| head of `01302019.NASDAQ_ITCH50` (first 20.8 MB, 03:03–04:19 ET) | 721,022 | 6,657 | 0 | 0 | 0 | 0 | 0 | 565 | 169,676 |
| `ex20101224.TEST_ITCH_50` (NASDAQ's test file, synthetic data) | 12,012 | 3,204 | 117 | 0 | 0 | 0 | 3 | 5,180 | 733,930 |

Every book counter is 0 on the production feed. In the test file 117 messages name orders it never adds and all three of its symbols end up crossed; the counters report both instead of hiding them. Only the first 20.8 MB of the production file were replayed; a full day has not been.

The head takes one command to rebuild: only the first 8 MB of the day's 4.76 GB gzip file are fetched, then cut at the last complete record.

```bash
python scripts/fetch_sample_head.py head.itch
# head.itch: 721,022 messages, 20,845,065 bytes, sha256 d7879afe7ea9eef2...
```

Messages are parsed with absolute byte offsets, so the FPGA parser can be diffed against this model message by message — the same cross-check discipline as econometrics (R↔Python), applied software↔hardware.

### Development

```bash
python tests/test_itch5.py                  # or: python -m unittest discover -s tests -v
ruff check .                                # ruff + mypy, config in pyproject.toml
mypy
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs the test suite on Python 3.10 and 3.12 with no dependencies, and `ruff` + `mypy` at pinned versions. Changes are recorded in [CHANGELOG.md](CHANGELOG.md).

### Quick start (0.0.1 environment, ~30 min)

> Requires Windows 10/11 with WSL2 enabled, or any Linux box (tested on Ubuntu 26.04; the fix script handles Ubuntu 24.04+ GCC layout).

```bash
# 1. Inside WSL/Ubuntu — install base deps
sudo apt-get install -y build-essential python3-pip g++-multilib wget git iverilog verilator

# 2. Download the official Bambu AppImage (~1.3 GB, EU server)
mkdir -p ~/tools && cd ~/tools
wget -c https://release.bambuhls.eu/bambu-latest.AppImage
chmod +x bambu-latest.AppImage && ./bambu-latest.AppImage --appimage-extract

# 3. Apply the path fixes (see "Gotchas solved" below)
git clone https://github.com/ljftwq-dev/agentic-fpga.git
sudo bash agentic-fpga/setup/bambu_appimage_fix.sh

# 4. Add to PATH
echo 'export PATH=$HOME/tools/squashfs-root/usr/bin:$PATH' >> ~/.bashrc && source ~/.bashrc

# 5. Verify with the official CHStone/adpcm example
git clone --depth 1 https://github.com/ferrandi/CHStone.git
mkdir adpcm && cp CHStone/adpcm/adpcm.c adpcm/ && cd adpcm
bambu adpcm.c --simulate -fwhole-program -fno-delete-null-pointer-checks
# expect: "Sim: Testbench returned: 0"
```

### Gotchas solved (2026-09, worth knowing even outside this project)

The official `bambu.polimi.it` apt repository **no longer resolves (NXDOMAIN)** — the AppImage is now the practical install path, but it hardcodes `/usr` paths. Six fixes are needed, all scripted in [`setup/bambu_appimage_fix.sh`](setup/bambu_appimage_fix.sh):

1. `/usr/share/panda` — technology libraries
2. `/usr/lib/panda` — bambu frontend libraries
3. `/usr/bin/clang-16` — must point at the **bundled** clang, not the vanilla LLVM release also shipped in the image
4. `libtinfo.so.5` — bundled copy beats the libtinfo6→5 symlink hack
5. `/usr/gcc_plugins` — clang plugins; without them, `-panda-*` options are rejected
6. `libbdd.so.0` — the only external dep of the plugins

Plus three Ubuntu 24.04+/GCC-15 era issues for the simulation flow: GCC platform-header layout (`bits/c++config.h`), 64-bit and 32-bit `-lstdc++` dev links (the testbench links with `-m32`).

### Roadmap (see [docs/ROADMAP-v0.3.md](docs/ROADMAP-v0.3.md) — 2026-10-28 "real trading infrastructure" redirect)

| Version | Scope | Status |
|---|---|---|
| 0.0.1 | Toolchain + official example simulation PASS | ✅ done |
| 0.1.0 | EMA+RSI streaming kernel; agentic loop (GLM writes C → Bambu → co-simulation vs NumPy → iterate, ≤10 rounds); CPU vs RTL benchmark | 🚧 next (semester) |
| 0.2.x | ITCH 5.0 feed handler (golden model ✅ `itch5/` → FPGA parser next) + order book matching kernel (fixed-point) | winter |
| 0.3.x | Host bridge into the live paper executor — tick-to-trade demo with measured end-to-end latency | winter–spring |
| 1.0.0 | tradeable tool — the open-source everyman's version of "algorithms straight into logic gates" | north star |

### Credits

- [Bambu / PandA](https://panda.dei.polimi.it) — HLS framework, Politecnico di Milano (GPLv3)
- [CHStone](https://github.com/ferrandi/CHStone) — benchmark suite
- [Yosys](https://yosyshq.net/yosys/) / [Verilator](https://www.verilator.org) / [cocotb](https://www.cocotb.org)

---

## 中文说明

### 为什么做这个

LLM 直接写 Verilog 的失败主因是"缺 RTL 专业知识"：在 VerilogEval 上，原版 GPT-4 的 pass@1 只有 43.5%（机器改写的那一组是 60.0%），一年后的 GPT-4 Turbo / GPT-4o 在"规范→RTL"任务上也只到约 59–63%（[Liu 等 2023](https://arxiv.org/abs/2309.07544)、[Pinckney 等 2024](https://arxiv.org/abs/2408.11053)）。本项目绕开这个失败源：**让 LLM 写普通 C，开源高层综合器 Bambu 负责把 C 编译成电路**，再用仿真对拍验证。

目前"LLM+验证闭环"派（AutoChip、RTLFixer 等）全部直接生成 Verilog，"HLS 应用"派全是人工写 C 没有智能体参与——两者交集为空白。而交易场景里每个策略、每个交易所协议、每个延迟预算都是**个性化设计需求**，人工 RTL 工程是瓶颈：

**芯片是个性化定制的生意，这个仓库造的是"电路印刷厂"，不是某一颗电路。**

### 当前状态 —— v0.0.1（环境里程碑，已验收）

- ✅ WSL2 + Ubuntu 26.04 全开源工具链：Bambu 2024.10 + Verilator 5.032 + cocotb 2.1.0 + Yosys 0.52，零 license 费用
- ✅ 官方示例 CHStone/adpcm 全流程：**C → RTL（9583 个触发器）→ Verilator 协同仿真 → PASS**（`Testbench returned: 0`）
- ✅ 用 Yosys 查看了生成的电路（上方电路图是 smoke kernel 的 RTL 级原理图）
- ✅ 2026-10-28：**ITCH 5.0 黄金参考模型**（`itch5/`）——覆盖规范全部 24 种消息的零依赖解析器 + 字节级精确构造器 + 影子订单簿 + 成交统计 + 样本文件统计与 trace 两个命令行工具；82 个测试全部通过（含固定种子的 fuzz）；NASDAQ 生产样本 `01302019.NASDAQ_ITCH50` 的开头（721,022 条消息）回放后订单簿的容错计数器全为 0。0.2.x 行情解析阶段的基石（见 [ROADMAP v0.3](docs/ROADMAP-v0.3.md)）

### ITCH 5.0 黄金参考模型（已就绪）

每个硬件模块都必须有一个与之对拍的软件孪生——`itch5/` 就是未来 FPGA 行情解析器与订单簿内核的孪生：

- `spec` —— ITCH 5.0 规范的 24 种消息长度，以及价格与时间戳约定（价格始终保持放大的整数，时间戳是自午夜起的纳秒数）
- `parser` —— 解码行情处理与订单簿需要的 13 种消息（S R H A F E C X D U P Q B），其余 11 种按长度跳过；每条消息都带绝对字节偏移。既能读原始流（`iter_messages`），也能读 NASDAQ 样本文件——它是 BinaryFILE 格式：每条消息前面有一个 2 字节长度（`iter_binaryfile`）
- `builders` —— 解析器的字节级逆运算，测试用它从两头钉死字段布局
- `book` —— 由 A/F/E/C/X/D/U 构建的影子订单簿。容错规则是写明的——指向未知订单的消息忽略、对活着的单号再发 Add 会替换、超过剩余数量的成交按剩余数量算、零股数或零价格的订单不进簿——每一类都有计数（`unresolved`、`duplicates`、`clamped`、`rejected`），干净的行情流上四个都必须是 0；`strict=True` 时改为直接抛异常
- `tape` —— 按行情流自己的规则统计每只股票的成交量和成交额：`P` 和 `Q` 算成交，`E` 按挂单的显示价算，`C` 只在 printable 时算（不可打印的那笔已经含在之后的 `Q` 批量成交里），`B` 把一笔成交撤回
- `stream` —— 同一个解码器，输入换成一块块的字节，socket、管道、`.gz` 文件都不需要先凑齐整块缓冲
- `stats` —— 样本文件的直方图 CLI（普通文件走内存映射，`.gz` 边解压边解析）；`--book` 把订单流回放一遍，打印订单簿的容错计数器、交叉的股票数和成交统计
- `trace` —— 每条消息一行规范文本（`<offset> <TYPE> key=value ...`），拿去和 FPGA 解析器的输出做 diff

```bash
python tests/test_itch5.py                      # 82 个测试，零依赖
python -m itch5.stats <sample.itch> --book      # 直方图 + 订单簿与成交统计回放
python -m itch5.trace <sample.itch> --book > golden.txt
```

测试钉住了什么：解析器与构造器都对照规范字段表的一份"可执行副本"；每种消息的截断、未知类型和长度前缀错误；分块解码器对照整块读取器，覆盖每一种二分切法、逐字节喂入和 300 次随机分块；成交统计的每条规则；固定种子的 fuzz（1,000 条构造器往返消息流按原始流、带真实长度前缀、带零前缀三种方式各解析一遍，300 段随机字节过两种读取器，500 条故意带故障的随机订单流逐消息对照一个独立的朴素实现）。

用 `stats --book` 在真实文件上跑出来的结果：

| 文件 | 消息数 | 存活订单 | unresolved | duplicates | clamped | rejected | crossed | 成交笔数 | 成交量 |
|---|---|---|---|---|---|---|---|---|---|
| `01302019.NASDAQ_ITCH50` 的开头（前 20.8 MB，美东 03:03–04:19） | 721,022 | 6,657 | 0 | 0 | 0 | 0 | 0 | 565 | 169,676 |
| `ex20101224.TEST_ITCH_50`（NASDAQ 的测试文件，合成数据） | 12,012 | 3,204 | 117 | 0 | 0 | 0 | 3 | 5,180 | 733,930 |

生产行情流上订单簿的每个计数器都是 0。测试文件里有 117 条消息指向它从未添加过的订单，三只股票到最后都处于交叉状态；计数器把这两件事都报了出来，而不是藏起来。生产文件只回放了开头 20.8 MB，完整的一天还没有跑。

这段开头一条命令就能重建：只下载当天 4.76 GB gzip 文件的前 8 MB，再在最后一条完整记录处截断。

```bash
python scripts/fetch_sample_head.py head.itch
# head.itch: 721,022 messages, 20,845,065 bytes, sha256 d7879afe7ea9eef2...
```

所有消息带绝对字节偏移解析，FPGA 解析器可以逐消息与本模型 diff——把计量经济学里 R↔Python 对拍的纪律，搬到软件↔硬件。

### 开发

```bash
python tests/test_itch5.py                  # 或者：python -m unittest discover -s tests -v
ruff check .                                # ruff 与 mypy，配置在 pyproject.toml
mypy
```

CI （[.github/workflows/ci.yml](.github/workflows/ci.yml)）在 Python 3.10 和 3.12 上零依赖地跑测试，并用固定版本的 `ruff` + `mypy` 做静态检查。改动记录在 [CHANGELOG.md](CHANGELOG.md)。

### 快速开始

见上方英文版 Quick Start（命令通用），修复脚本在 `setup/bambu_appimage_fix.sh`。

### 踩坑实录（2026-09）

官方 apt 源域名已全球失效（NXDOMAIN），AppImage 成为实际安装途径，但它写死了 `/usr` 绝对路径，需要六处软链修复（脚本已固化）；另有三处 Ubuntu 24.04+/GCC15 时代的头文件布局与 32 位链接问题。全部修复可一键重放。

### 路线图（详见 [docs/ROADMAP-v0.3.md](docs/ROADMAP-v0.3.md) —— 2026-10-28"真交易基础设施"定调）

| 版本 | 内容 | 状态 |
|---|---|---|
| 0.0.1 | 工具链 + 官方示例仿真 PASS | ✅ 已完成 |
| 0.1.0 | EMA+RSI 流式内核；agentic 闭环（GLM 写 C → Bambu 综合 → NumPy 对拍 → 迭代，≤10 轮熔断）；CPU vs 电路对比 | 🚧 下一步（本学期） |
| 0.2.x | ITCH 5.0 行情解析器（黄金模型 ✅ `itch5/`，下一步 FPGA 侧）+ 订单簿撮合内核（定点化） | 寒假 |
| 0.3.x | 主机桥——接进正在实盘跑的模拟盘执行器，tick-to-trade 延迟实测 | 寒假—开春 |
| 1.0.0 | 可交易工具——"算法直接进逻辑门"的开源平民版 | 终极目标 |

完整规格书见 [docs/SPEC-v0.2.md](docs/SPEC-v0.2.md)（英文/中文对照表格）。

## License

MIT — see [LICENSE](LICENSE). Generated RTL inherits Bambu's GPLv3/LGPLv3 component licensing where applicable.
