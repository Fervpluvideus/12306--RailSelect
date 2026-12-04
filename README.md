# 铁路智选 RailSelect v0.1

本地可运行的整合原型，非官方产品。面向中国铁路复杂选票：同车分段、同站换乘、昼夜席别、高普混搭、多目标排序，及逐段辅助下单。

## 先试用（无需联网或第三方 Python 包）

1. 安装 Python 3.10 或更新版本，解压整个 ZIP。
2. 在解压后的目录打开终端，执行 `python app.py`（macOS/Linux 可用 `python3 app.py`）。
3. 浏览器访问 http://127.0.0.1:8765 。默认是虚构的甲站到丁站演示；点击开始规划。它不会访问 12306 或提交订单。
4. 退出时在终端按 Ctrl+C。仅本机监听，不建议对外开放。

## 实时查询（可选）

安装 Git 后，在目录执行 `python setup.py`，克隆上游 Python CLI 并安装 requests。首次安装需要网络。随后启动 app.py，选择实时查询，填写准确车站名和日期。默认按成人单人票查询，不保证学生票价格。上游版本未固定；安装前请阅读上游源码、许可证与安全说明。需要复现时记录 setup.py 打印的 commit SHA。可设置 TRAIN_ASSISTANT 为已经审阅的 client.py 绝对路径。

## 开源集成关系

- [tensor-x/12306-train-assistant](https://github.com/tensor-x/12306-train-assistant)：通过 JSON CLI `left-ticket`、`route`、`transfer-ticket` 获取余票、票价、经停和候选中转；`book` 供本机显式逐段购票。实际集成接口依据读取的上游 client.py 实现，未复制上游源码；安装时独立获取。其 fork 自 myxtype/12306-train-assistant。
- [xinyuqinfeng/rail-planner](https://github.com/xinyuqinfeng/rail-planner)：可选通过本地 GUI 的 `/api/search` 接入离线 A* 候选路线（最多3个候选，每个最多4段），再对每段调用实时查询重新确认。按其 README 准备数据库并启动 GUI，确保监听 127.0.0.1:17890，然后勾选网页的离线规划器选项。未打包数据或二进制；此适配未实际联调。
- [1311523821/train-planner](https://github.com/1311523821/train-planner)：参考其同车接续和中转换乘策略；本原型自行实现相同思路，并非直接引入该项目代码。
- [EasonWheng/RailGPT](https://github.com/EasonWheng/RailGPT)：参考工具证据优先设计；未直接集成其代码。可选 AI 解析器采用 OpenAI-compatible API。

## AI 自然语言（可选）

默认使用结构化表单和确定性算法，无需模型 API。若希望 AI 解析自然语言，设置环境变量 `RAIL_AI_BASE`（如 `https://api.deepseek.com/v1`）、`RAIL_AI_MODEL`（使用服务商当前支持的模型）、`RAIL_AI_KEY`（自己的密钥）；重新启动。Windows PowerShell 使用 `$env:RAIL_AI_BASE = 'https://api.deepseek.com/v1'` 等，macOS/Linux 使用 `export RAIL_AI_BASE='https://api.deepseek.com/v1'` 等。不要将密钥写进代码或公开分享。点击 AI 解析偏好时，输入会发送给该服务商；模型只负责提取条件，请检查后手动运行。没有接入或测试实际模型账号。

## 购票（可选，建议优先在官方渠道手工购买）

实时方案提供逐段票务清单和 JSON 下载，模拟方案不提供订单文件。需实际购票时，先核实所有区间、日期、席别、票价和余票，再按 12306 官方规则购买。优先使用官方同车接续或联程订单，避免分段订单不能同时成功。

高级用户若确需使用 CLI：

```
cd vendor/12306-train-assistant
python client.py qr-login-create
python client.py status
```

扫码登录后回到本项目根目录，把实时方案的 order.json 放在目录中：

```
python book.py order.json --leg 1
```

默认是上游 dry-run，可能访问已登录的真实订单预检查接口，但不最终提交。确认全部区间能买且你接受部分出票风险后，才可执行 `python book.py order.json --leg 1 --submit`，输入姓名和 SUBMIT 确认。每次仅一段，不自动批量提交，不自动支付。需在官方12306复核订单和付款。不要盲目重试、上传 cookie 或订单信息。姓名通过本地子进程参数传入上游，可能被同机其他有权限的进程看到。

## 优化逻辑和限制

- 同车接续按内部 train_no + 始发日期匹配同一服务；优先检查靠近睡眠起止的经停站。支持两个区间，不保证所有接续均能被官方合并成一个订单。
- 同站中转按实际到发日期与车站匹配，最小换乘默认30分钟（不是铁路保证）；允许手工增加最多3个枢纽。
- 每个区间逐一考虑硬座/硬卧/软卧/二等座/一等座的可售余票和已知价格。未知价格不计入已核实候选；铺位及最终价格以订单为准。
- 分数 = 票价 + 每小时耗时成本 × 总耗时 + 夜间无卧铺成本 × 未覆盖时长 + 每次换车20元 + 每次夜间换段12元 + 每次同车换段3元。分数只是用户偏好的折算，不是实际票价。夜间必须卧铺允许15分钟容差。G/D/C 作为动车组类别，其余作为非动车组的简化判别；不等于线路类型。最优是有限候选中的最优。
- 默认实时最多36次上游调用、3个直达车次各2个经停候选、4个官方换乘候选。结果组合有限，可能漏掉更优路线；遇限流、接口失败、预算用尽时给出警告。实时数据不具备事务一致性，不能保证下单时仍有票。
- 尚未测试实际12306联网、身份核验、订单提交、付款或真实模型服务；没有正式部署公网。网页不存账号，不自动支付。第三方工具可能因12306接口改变、限流或服务条款而失效，请遵守铁路规则。

## 验收

`python -m unittest -v`。测试覆盖模拟昼夜分段、高普混搭、跨午夜、最小换乘间隔、预算、输入验证和缺失价格。模拟价格及车次全部虚构。