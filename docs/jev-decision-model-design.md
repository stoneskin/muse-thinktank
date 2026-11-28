# Jev 进 thinktank：设计笔记

> 状态：草稿，待 Stone review。只写意图与原则，不写实现细节；数字与阈值留待 Phase 0 数据再定。
> 日期：2026-11-23

## 一句话结论

Jev 以**决策模型**的身份进 thinktank，不当 judge、不当陪审员。两个落点：① eval harness 的打分器；② panel 答案的预排序。路由（选档）是第三个、可选的落点。

## 原则：答案空间定了没有

Jev 只会三件事：Choice（最多 255 选）、Score（1–5 打分）、Noul（0–1 概率），不写字、不推理。thinktank 里凡是**答案空间事先钉死、量又大**的判断，Jev 都能接；凡是**产出就是文字推理本身**的活，它接不了。

- Judge 的产出是 verdict + 理由 + 综合结论——文字本身就是产品，Jev 接不了。
- Panel 陪审员要回答开放问题——答案空间没钉死，Jev 接不了。
- Eval 打分（过/不过、1–5 分）、panel 答案排序（谁优谁劣）、选档（快问还是深挖）——答案空间钉死了，Jev 能接。

## 落点一：eval harness 的打分器（先做）

- **接什么**：eval 回归里原来由 LLM judge 做的打分——golden cases 的过/不过、1–5 分。
- **不接什么**：golden set 的标准答案仍由人定；Jev 与 LLM judge 打分不一致时，以现有的人终审路径处理，不自动取信 Jev。
- **为什么先做这处**：量最大（一次回归判几百次），答案空间最死，Hamel 那篇的用法就是这个：一个失败模式配一个 judge。
- **前置条件**：先在 thinktank 自己的 golden cases 上验校准——Jev 输出的概率 ≠ 可信的概率，阈值（比如多少分算过）用自己的数据量出来，不用默认 0.5、不抄 Iron Giant 的经验值。

## 落点二：panel 答案的预排序（后做）

- **接什么**：judge 动笔之前，Jev 先给每个 panel 答案打分或排个序；judge 只细读排前面的，或只裁决分差小的。
- **不碰什么**：judge 的结构化契约不变（`validate_judge` 照常把关）；judge 的拒绝权不变（空答、答非所问照常拒）；全拒 fail-closed、judge 失败走人终审的路径不变。
- **为什么值得做**：cheap 档的 gpt-5-mini judge 有空输出、没 JSON 的前科，预排序让 judge 输入变短、也更稳。目标是稳定性与速度，不是省钱。

## 落点三（可选）：路由选档

- 问题进来先让 Jev 选档（Choice）：快问走 cheap，疑难走 standard/premium。相当于 #20 路由那篇的级联，Jev 当分流器。
- 只在前两个落点跑通之后再议，不单独立项。

## 诚实账：省的钱很小

- thinktank 单次运行本来就便宜（约 $0.007–$0.08），Jev 再便宜也省不出多少。赢的是速度（70–500ms 一次判断）与稳定性，批量场景（周六轻扫、eval 回归）才划算。
- Jev 厂商说的"快 193 倍、便宜 444 倍"是厂商口径，独立复测打折后约快 3–5 倍、便宜约 40 倍，别直接引用。价格是 2026-11-17 的快照（$0.042/1M input、output 免费），动手前复核。
- Jev 是 TypeSafe AI 的托管产品，引入即引入一家厂商依赖（调用走 OpenRouter，见已定）；本地臂不跑（见已定）。

## 验收（Given / When / Then）

- **Given** 一批已有标准答案的 golden cases，**When** Jev 逐条打分，**Then** 与人/LLM judge 的一致率达到事先写死的线（具体数值待 Phase 0 数据定，不拍脑袋），低于线就不用。
- **Given** Jev 调用失败或超时，**When** 落点一/二触发，**Then** 自动退回现有行为（LLM judge 单独跑），不让整轮失败、不静默吞掉。
- **Given** 任意一轮，**When** Jev 参与，**Then** 运行记录里能分清哪次判断是 Jev 的、哪次是 LLM judge 的，事后可审计。

## 已定（Stone 2026-11-23）

- **调用走 OpenRouter**，不走 TypeSafe 直连。
- **先用于 stock**：校准集与首个落点用 stock 方向（`docs/golden-cases/stock` + stock eval），code-review / docs 不在首批。
- **不跑本地臂**：不用 Strands Decider 2B 并行，Jev 一家先行。

## 待定

- 一致率的线定多少（Phase 0 数据后定）？
