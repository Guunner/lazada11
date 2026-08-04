# Lazada Thailand API CLI

这是一个面向 Windows 的 Python SDK 与命令行工具，通过 Lazada 官方 Open Platform 连接泰国站卖家数据。它支持多应用、多店铺、OAuth 授权、令牌自动刷新、订单/商品/库存常用接口，以及任意官方 API 路径调用。

本项目不会抓取 `sellercenter.lazada.co.th` 的网页私有接口，也不会保存浏览器 Cookie。所有请求仅发往 Lazada 官方授权域名 `auth.lazada.com` 和泰国 Open API 域名 `api.lazada.co.th`。

## 功能

- HMAC-SHA256 官方签名规则
- Windows Credential Manager 安全保存 App Secret、Access Token 和 Refresh Token
- `%APPDATA%\lazada-api\config.toml` 保存不敏感的应用/店铺配置
- OAuth `state` 一次性校验，授权码换令牌
- Access Token 到期前 30 分钟自动刷新并保存最新 Refresh Token
- GET 超时和 429/502/503/504 的有限重试；POST 超时不盲目重试
- 订单、商品、库存命令和通用 `call` 命令
- 多店铺别名、默认店铺、JSON 输出与统一错误类型

## 环境要求与安装

- Windows 10/11
- Python 3.11 或更高版本
- 已通过审核的 Lazada Open Platform 开发者账号和应用

```powershell
cd projects\lazada-api-cli
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
lazada-api --help
```

如果 `lazada-api` 不在当前 PATH，可使用：

```powershell
.\.venv\Scripts\lazada-api.exe --help
# 或
.\.venv\Scripts\python.exe -m lazada_api_cli --help
```

## 一、在 Lazada Open Platform 准备应用

1. 登录 [Lazada Open Platform](https://open.lazada.com/)，注册开发者并创建应用。
2. 选择与业务真实用途一致的应用类别。自用应用通常受授权卖家白名单限制；商业应用可能需要在服务市场发布/订阅后才能授权。
3. 在应用中登记一个准确的 HTTPS Callback URL。工具中配置的 URL 必须逐字匹配平台登记值。
4. 取得 App Key 和 App Secret。
5. 在应用的 API Permission Group 中申请实际需要的权限。订单、商品和库存属于不同权限组；未激活的权限会被网关拒绝。
6. 如果应用采用 “Allow binding user to authorize”，先在授权卖家白名单中加入目标泰国店铺。

官方资料：

- [Getting started](https://open.lazada.com/apps/doc/doc?docId=108130&nodeId=10533)
- [Seller authorization introduction](https://open.lazada.com/apps/doc/doc?docId=108260&nodeId=10777)
- [Request API permission](https://open.lazada.com/apps/doc/doc?docId=108131&nodeId=10535)
- [Signature algorithm](https://open.lazada.com/apps/doc/doc?docId=108068&nodeId=10400)
- [API Reference](https://open.lazada.com/apps/doc/api)

## 二、本地配置应用和店铺

添加应用。App Secret 只在隐藏提示框输入，不要把它放进命令参数、聊天、截图或 `.env`：

```powershell
lazada-api app add primary `
  --app-key YOUR_APP_KEY `
  --redirect-uri https://your-domain.example/lazada/callback
```

添加店铺并设为默认：

```powershell
lazada-api shop add main --app primary --default
lazada-api app list
lazada-api shop list
```

多店铺示例：

```powershell
lazada-api shop add backup --app primary
lazada-api shop use backup
```

别名只能包含小写字母、数字和连字符，长度为 1–63 个字符。运行参数也可由以下环境变量覆盖：

```powershell
$env:LAZADA_API_SHOP = "main"
$env:LAZADA_API_TIMEOUT = "20"
$env:LAZADA_API_RETRIES = "2"
```

## 三、完成 OAuth 授权

生成授权链接：

```powershell
lazada-api auth url --shop main
```

在浏览器打开输出链接，选择 Thailand，登录目标卖家账号并授权。Lazada 随后跳转到 Callback URL，其查询参数中包含 `code` 和 `state`。授权码通常只能使用一次且有效期很短，应立即交换：

```powershell
lazada-api auth exchange --shop main --code RETURNED_CODE --state RETURNED_STATE
lazada-api auth status --shop main --json
lazada-api auth refresh --shop main
```

`state` 必须与本机生成值一致且不超过 10 分钟。工具成功交换后会删除该值。Access Token 临近到期时会自动刷新；也可用 `auth refresh` 手动刷新。Refresh Token 过期后必须重新授权。

## 四、调用常用接口

订单：

```powershell
lazada-api orders list --shop main --param limit=10 --param offset=0 --json
lazada-api orders get 123456789 --shop main --json
lazada-api orders items 123456789 --shop main --json
```

商品与库存：

```powershell
lazada-api products list --shop main --param limit=20 --json
lazada-api products get 123456789 --shop main --json
lazada-api inventory get 123456789 --shop main --json
```

库存更新为写操作，输入必须符合 Lazada 对 `/product/stock/sellable/update` 的当前 API 定义和你的仓库类型。建议先在测试店铺验证；自动验收不会执行库存写入：

```powershell
lazada-api inventory update --shop main --data-file .\inventory-update.json --json
```

官方库存概览：[Inventory Management API](https://open.lazada.com/apps/doc/doc?docId=121234&nodeId=42715)。单次请求最多支持的 SKU、库存下限和限流规则以应用控制台中的最新 API 文档为准。

## 五、调用任意官方接口

通用调用仅接受形如 `/seller/get` 的相对 API 路径，不接受完整 URL、`//host`、路径穿越或控制字符：

```powershell
lazada-api call /seller/get --shop main --json
lazada-api call /orders/get --shop main `
  --param limit=10 `
  --param created_after=2026-08-01T00:00:00+08:00 `
  --json
```

`--param key=value` 会把合法 JSON 标量/数组/对象解析为对应类型，普通文本保持字符串。也可一次传入 JSON 对象：

```powershell
lazada-api call /orders/get --shop main `
  --data-json '{"limit":10,"offset":0}' `
  --json
```

写接口必须明确指定 POST：

```powershell
lazada-api call /some/official/write/path --method POST --shop main `
  --data-json '{"payload":"value"}' --json
```

请先在 [API Reference](https://open.lazada.com/apps/doc/api) 查明准确路径、方法、参数格式和权限。工具负责鉴权、签名和传输，不会绕过应用权限。

根命令的 `--timeout` 可覆盖单次运行的 API 超时，`--debug` 会增加经过限长和脱敏的错误类型上下文：

```powershell
lazada-api --timeout 12.5 --debug call /seller/get --shop main --json
```

这两个选项要写在子命令之前。即使开启调试，也不会主动打印 App Secret、令牌、签名或 OAuth 授权码。

## Python SDK 示例

```python
from lazada_api_cli.api.orders import OrdersAPI
from lazada_api_cli.runtime import Runtime

client = Runtime().client_for_shop("main")
orders = OrdersAPI(client).list_orders(limit=10, offset=0)
print(orders)
```

也可直接调用官方路径：

```python
result = Runtime().client_for_shop("main").call(
    "/seller/get",
    {},
    method="GET",
)
```

## 配置与安全

- 不敏感配置：`%APPDATA%\lazada-api\config.toml`
- App Secret：Windows Credential Manager，服务名 `lazada-api:app:<alias>`
- 店铺令牌：Windows Credential Manager，服务名 `lazada-api:shop:<alias>`
- 临时 OAuth state：Windows Credential Manager，服务名 `lazada-api:oauth:<alias>`
- `.env`、虚拟环境、缓存、覆盖率和构建产物均已加入 `.gitignore`

删除本地店铺只会清理本机配置/令牌，不等于在 Lazada 撤销应用授权。需要彻底撤销时，请在 Lazada 平台的卖家授权管理或应用管理中操作。切勿提交配置导出、令牌、Secret 或浏览器 Cookie。

## 故障排查

- `Signature` 错误：检查 App Key/Secret 是否属于同一应用、系统时间是否准确、API 路径和参数名是否与官方文档一致。
- Callback URL 不匹配：平台登记值和 `app add` 的 `--redirect-uri` 必须完全相同，包括协议、路径、结尾斜杠和查询部分。
- `state` 不匹配/过期：重新执行 `auth url`，使用最新回调中的 `code` 和 `state`。
- 无权限：在 App Console 的 API Permission Group 申请对应权限，并确认应用状态、授权策略、卖家白名单或服务订阅条件。
- Token 失效：先重试让工具自动刷新；如果 Refresh Token 已失效，重新执行 OAuth 授权。
- 429/限流：降低并发和调用频率。GET 会有限退避重试，POST 不会在超时后自动重放，以免重复写入。
- POST 超时：结果可能已经生效，先通过读取接口确认，不要立即重复提交。
- Windows 凭据错误：确认当前 Windows 用户可以使用 Credential Manager，并且未禁用 Python `keyring` 后端。

## 开发验证

```powershell
.\.venv\Scripts\python.exe -m pytest --cov=lazada_api_cli --cov-report=term-missing -v
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m compileall -q src
```

真实账号验收只执行 `/seller/get`、订单或商品读取。除非已人工检查请求体并明确接受库存变化，不要把库存写接口作为连通性测试。
