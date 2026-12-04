# Render 免费部署
将本目录内容上传至单独的 GitHub 仓库根目录（不要上传本地 Cookie、账号、API Key）。在 Render Dashboard → New → Blueprint，连接该仓库，确认只有一个 Free Web Service，再部署。也可手动创建 Web Service，选择 Python、Free、Build Command `python setup.py`、Start Command `python app.py`；设置 `RAIL_CLOUD=1`、`RAIL_ENABLE_LIVE=0`。健康检查路径 `/health`。不创建数据库或付费服务。

默认公网端只开放模拟规划，不提供登录、下单。真实查询需设置 `RAIL_ACCESS_PASSWORD`（自行生成强密码，浏览器 Basic Auth 用户名 railselect）以及 `RAIL_ENABLE_LIVE=1`，然后联网实测；免费平台出站限制可能导致查询失败。模型接口需另配 `RAIL_AI_KEY`、`RAIL_AI_BASE`、`RAIL_AI_MODEL`，且必须设置访问密码；模型可能产生独立费用。不要将任何密钥提交 GitHub。12306 购票在官方渠道完成。

上游 CLI 由 setup.py 从公开仓库克隆；尚未验证云端安装或12306实时响应，部署前应审查上游源码。当前使用 Python 自带 HTTPServer，仅供个人低并发测试，不作为生产级服务。免费实例休眠、网络限制与额度以 Render 实际账户为准。