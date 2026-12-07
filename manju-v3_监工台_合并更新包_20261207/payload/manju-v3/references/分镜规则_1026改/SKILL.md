---
name: fenjing-1026
description: 1026漫剧（manju 执行版）。漫剧（16:9或9:16，3D／2D，默认写实国漫3D）全集分镜：剧本进来，逐集写、逐集脚本把关，出能被下游直接解析、绑定资产、自动抽卡的漫剧分镜。以 1024 自动化分镜为骨架（原词零差错、格式机读），加漫剧通用层（固定声线、模型生成的漫符、尺度镜、兽和形态资产、写实国漫写法、男女频都写光）和可插拔题材包。本版相对 1026 原文：档位压成卡前／卡后两档，项目模式决定第 11 集起是否降档（精品＝全剧卡前、常规＝1–10 卡前 11 起卡后、下沉世情＝全剧卡后）；备用镜与覆盖镜全部删除，只产出正式镜。用户说 1026、1026漫剧、漫剧分镜、漫剧全集分镜、萌宝分镜、团宠漫剧、万兽听令、漫剧目标模式时使用。真人短剧用 1024，不要用本 skill。
metadata:
  version: "1026-manju-1"
  updated: "2026-11-02"
  base: "fenjing-1024 1.0.2（tools 和 references/1024 原样收录，未改动）"
  changes: "1.1.0：新增漫剧通用层 A9，男女频都每镜写光（男频硬光、女频柔光）；manju_check 加 E-男频光。"
---

> **manju 改造版（2026-11-30）**。相对 1026 原文改了三处，其余一字未动：
>
> 1. **档位改为卡前／卡后两档**：项目模式决定排期（精品＝全剧卡前、常规＝1–10 卡前 11 起卡后、下沉世情＝全剧卡后）。原「精品」「二卡前」「量产」档位规则作废，集数边界固定在第 11 集。
> 2. **外部路径改绝对**：`tools/`、`templates/`、`codex/`、`examples/`、`types/` 指回原包 `C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/`；1024 骨架指回 `manju-v3/references/分镜规则_1024改/references/`。原包 `baokuan-hpfj/` 一个字没动。
> 3. **备用镜与覆盖镜全部删除**（2026-11-28 用户令：对他没有意义）。本版只产出正式镜；原「备用镜」「覆盖镜」两节、集头统计字段、风险预算里的配备用镜、E-备用镜／E-覆盖镜 检查项一并作废。
>
> 入口 `SKILL.md`，五份规则在 `references/` 下。单独调用与走 manju 派工单读同一份。

# 1026漫剧

把漫剧剧本编译成下游能直接用的全集分镜。**一句话标准：原词一个字不错；孩子可爱，表演可爱，声音可爱；格式一个样，机器读得准；发散的地方一定有兜底。**

第一部《万兽听令！我在宗门当团宠》的**第1集已经在 DSH 里和导演一起定稿**（2026-10-26），放在 `C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/examples/万兽听令_第1集定稿项目/`。它是本 skill 的精品样板，也是这部戏的第1集正式稿。项目锁里登记了它的哈希，Codex 一律不改。

## 构成

| 层 | 内容 | 文件 |
| --- | --- | --- |
| 1024 骨架（原样） | 原词、说话人、声源、格式、景别节奏、防污染、外形、否定句、风格词、光影、接戏、卡前卡后分档、待裁定 | `C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/`、`C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/tools/` 中的 1024 原版工具 |
| 漫剧通用层 | 集头、固定声线、兽和形态、尺度镜、运镜写法、法术五步、写实国漫、光（A9：男频硬光／女频柔光） | `references/漫剧通用层.md` |
| 题材包 | 萌宝团宠：动作库、台词演法、萌点三拍、威萌切换、喜剧、漫符库 | `references/题材包_萌宝团宠.md`，扩展方法见 `references/题材包_扩展说明.md` |
| 质量核心 | 发散层、约束层、兜底层（风险预算、评估卡、流程兜底、防漂移） | `references/发散与兜底机制.md` |

## 优先级

1. 导演当前指令
2. 剧本原词、说话人、声源、顺序、分集边界
3. 项目锁：卡点、档位、镜数秒数、近景率、口子、定稿集、角色表
4. 本 skill 的硬规则：1024 硬规则加漫剧附加硬规则
5. 题材包里的发散手法
6. 定稿样板：只学写法，不抄内容

## 开工前和导演确认（每部戏一次）

1. 档位模式：精品（全剧卡前）／常规（1–10 卡前、11 起卡后）／下沉世情（全剧卡后）。
2. 各档镜数、秒数。秒数下限必须保住。
3. 角色表：正式名、别名、`role`、`minor`、`type`（人、兽、群、兽群）、`voice`（固定声线）。
4. 题材包和 `channel`（男频／女频；**男女频都每镜写光**，女频柔光做美、男频硬光做爽，见漫剧通用层 A9）。
5. 第1集单独做，导演定稿后，在项目锁 `manju.final_eps` 登记哈希，再进目标模式。

## 档位（卡前 / 卡后；2026-11-30 用户定）

精品档取消。项目开工选模式，模式决定每一集用哪档：

| 模式 | 1–10 集 | 第 11 集起 |
| --- | --- | --- |
| 精品 | 卡前 | 卡前 |
| 常规 | 卡前 | 卡后 |
| 下沉世情 | 卡后 | 卡后 |

| 档 | 要什么 | 缺省镜数／秒数 | 兜底 |
| --- | --- | --- | --- |
| 卡前 | 开场钩子、新人物亮相、本集最强回合、集尾钩子；漫符 1–4 处 | 60–85 镜／140–180 秒 | 风险分≥2 必须拆镜或简化，不出备用镜 |
| 卡后 | 开场钩子、集尾钩子；新人物与最强回合按剧本需要；漫符 0–2 处，近景率 80%–85%，台词镜不推特写 | 35–50 镜／80–110 秒 | 风险分≥2 必须拆镜或简化，不出备用镜 |

集数边界固定在第 11 集，不看「一卡」在哪。原「精品」「二卡前」「量产」档位规则作废（2026-11-30）。

## 每集流程（manju-v3 内嵌执行）

1. 由 manju-v3 主流程运行 `scripts/storyboard.py brief --project "$P" --ep N` 生成派工单；不调用外部 `baokuan-hpfj/tools`。
2. 只读派工单、项目锁、角色表、上一集末态卡和本目录 `references/` 下的规则包。
3. 逐镜手写 `06_分镜/EPxx.md`，只有正式镜。评估与末态信息按派工单要求写入项目产物，不新建外部 `out/EXX.md` 工作包。
4. 由 manju-v3 主流程运行 `scripts/check_storyboard.py --project "$P" --file "$P/06_分镜/EPxx.md" --ep N --mode director`。**错误必须清零。**
5. 人工自查脚本查不了的项：表演、萌度、轴线、接戏、光向。
6. 由 manju-v3 主流程运行 `scripts/storyboard.py seal --project "$P" --ep N` 封存；进入下一集。

**脚本的边界：** 正文逐集逐镜手写，禁止用模板、脚本或正则批量生成、批量替换。检查不过就改分镜，不改检查。外部 `baokuan-hpfj/tools/` 只作原包来源留档，不是 manju-v3 的运行依赖。

## 漫剧附加硬规则一览（`manju_check.py`）

| 代码 | 要点 |
| --- | --- |
| E-集头 | 第一行写成“16:9 3D漫剧。正式镜头N个，成片占用X秒。”，数字与正文一致；不写备用镜、覆盖镜统计 |
| E-声线 | 台词镜（含 OS、VO 和兽说话）在原词后面逐字照抄角色表 `voice` |
| E-萌宝光 | 未成年主角的近景类台词镜要写眼神光 |
| E-男频光 | `channel` 是男频时，每个正式镜都要写光（方向—落点—效果）；出现平光、柔光箱、磨皮、均匀照明即报错；俯拍／仰拍的权力镜另给提醒，建议写光比或阴影落点。见漫剧通用层 A9；`"light_required": false` 可关，仅限导演明确要求 |
| E-风险兜底、E-风险预算 | 风险标签：升格、大运镜、主观、叠加漫符、儿童与兽接触、群体、变身。按档拆镜或简化，不出备用镜 |
| E-漫符 | 一镜一个漫符；台词镜不用叠加式；叠加密符按档控频；同一种每集最多2次 |
| E-评估卡 | 必须有评估卡；尺度镜、亮点、放宽申请都要经脚本核实 |
| E-近景率（放宽） | 只在项目锁 `manju.relax` 的预设区间内由评估卡放行，超出区间写进待裁定 |
| E-定稿被改 | 定稿集的正文哈希和登记值对不上，立刻停下 |

## 交付

- 逐集文件 `06_分镜/EP01.md`……，每集按派工单要求保留评估和末态信息。
- manju-v3 交付前以 `scripts/storyboard.py verify --project "$P" --ep all` 与 `scripts/check_storyboard.py --mode director` 的门禁结果为准。
- 外部 `baokuan-hpfj/tools/manju_progress.py`、`manju_merge.py`、`manju_selftest.py` 是原包流程留档，manju-v3 内不执行。

## 参考文件

- [漫剧通用层](references/漫剧通用层.md)｜[题材包_萌宝团宠](references/题材包_萌宝团宠.md)｜[发散与兜底机制](references/发散与兜底机制.md)｜[题材包_扩展说明](references/题材包_扩展说明.md)
- 1024 原文：[格式规范](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/格式规范.md)｜[画面写法](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/画面写法.md)｜[台词与声源](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/台词与声源.md)｜[档位与模型](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/档位与模型.md)｜[精品与一卡前写法](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/精品与一卡前写法.md)｜[女频_第1集与一卡前](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/女频_第1集与一卡前.md)｜[男频_第1集与一卡前](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/男频_第1集与一卡前.md)｜[逐镜与逐集自查](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/逐镜与逐集自查.md)｜[待裁定与全集验收](C:/Users/Administrator/.workbuddy/skills/manju-v3/references/分镜规则_1024改/references/待裁定与全集验收.md)
- 模板：[项目锁](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/templates/项目锁.md)｜[评估卡](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/templates/评估卡.md)｜[观赏任务表](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/templates/观赏任务表.md)｜[末态卡](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/templates/末态卡.md)｜[AGENTS.md](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/templates/AGENTS.md)
- 启动词：[C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/codex/目标模式提示词](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/codex/目标模式提示词.md)
- 定稿样板：[万兽听令第1集](C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/examples/万兽听令_第1集定稿项目/out/E01.md)

## 运行位置（WorkBuddy 内置版，2026-11-28）

本目录是 `manju-v3/references/分镜规则_1026改` 的内嵌规则包。运行时不依赖 `C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj`；该路径只说明原包来源，不作为命令输入。manju-v3 的派工、门禁、封存和复核统一走 `manju-v3/scripts/storyboard.py` 与 `manju-v3/scripts/check_storyboard.py`。

## 标准文档补全（2026-10-26 安装核验）

原交付包遗漏了上述 1024 规则引用的 `C:/Users/Administrator/.workbuddy/skills/baokuan-hpfj/types/` 来源文档及 1024 标准总表，现已从本机同版 `fenjing-1024 1.0.2` 补齐原文。查完整标准、光影／关系调度的详细依据或历史引用路径时，读 [标准总表与来源索引](references/标准总表.md)。当前执行优先级仍按本文件；1024 来源表中的旧模型预算、真人集头和旧验收命令按索引映射到 1026 当前规则。
