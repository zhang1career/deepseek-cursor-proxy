# DeepSeek Cursor Proxy Docker 部署指南

本文档介绍如何使用 Docker 运行 DeepSeek Cursor Proxy，为本地 Cursor 提供访问 DeepSeek API 的兼容代理服务。

## 可行性说明

该方案**可行**，原因如下：

- 代理本身是轻量 Python HTTP 服务，运行时依赖 `PyYAML` 与 `PyMySQL`
- 容器内监听 `0.0.0.0:9000`，通过端口映射暴露给宿主机
- 容器默认监听 `0.0.0.0:9000`，映射到宿主机后可用 ngrok / Cloudflare Tunnel 暴露公网 HTTPS
- `reasoning_content` 缓存存储在 MySQL，容器重启不丢失上下文

**注意**：Cursor 要求 Custom Model 的 Base URL 为公网 HTTPS 地址，不能直接填 `localhost`。本地 Docker 场景下，推荐在宿主机运行 `ngrok http 9000`（或部署到有公网入口的服务器）。

## 目录结构

```
.
├── Dockerfile                   # Docker 镜像构建文件
├── docker-build.sh              # 构建脚本
├── docker-entrypoint.sh         # 容器启动脚本
├── requirements.txt             # Python 运行时依赖
├── pyproject.toml               # 应用包定义
└── DOCKER_README.md             # 本文档
```

## 快速开始

### 1. 前置要求

- Docker 已安装
- [ngrok](https://ngrok.com/) 账号与 authtoken（本地 Cursor 场景必需）
- DeepSeek API Key（在 Cursor Custom Model 中配置，代理会转发 Authorization）
- MySQL 数据库（默认 `ds-proxy`，建表 SQL 见 `sql/reasoning_cache.sql`）

### 2. 构建镜像

```bash
./docker-build.sh

# 或指定版本号
./docker-build.sh v0.1.1
```

### 3. 启动容器

```bash
docker run --rm -d \
  --name deepseek-proxy \
  -p 9000:9000 \
  -v deepseek-proxy-data:/data \
  deepseek-cursor-proxy:latest
```

### 4. 暴露公网 HTTPS（本地 Cursor 必需）

Cursor 不接受 `localhost` Base URL，需要在宿主机用 ngrok 暴露代理端口：

```bash
ngrok http 9000
```

ngrok 会输出公网 URL，例如 `https://xxxx.ngrok-free.dev`。Cursor Base URL 填写：

```text
https://xxxx.ngrok-free.dev/v1
```

### 5. 配置 Cursor

在 Cursor 中添加 Custom Model：

- **Model**: `deepseek-v4-pro` 或 `deepseek-v4-flash`
- **API Key**: 你的 DeepSeek API Key
- **Base URL**: 日志中的 `api_base_url`（例如 `https://xxxx.ngrok-free.dev/v1`）

## 环境变量

| 变量 | 默认值 | 说明 |
|------|--------|------|
| `DATA_DIR` | `/data` | 配置与缓存目录（建议挂载 volume） |
| `HOST` | `0.0.0.0` | 监听地址 |
| `PORT` | `9000` | 监听端口 |
| `NGROK` | `false` | 是否在容器内启动 ngrok（需自行挂载 ngrok 二进制） |
| `NGROK_AUTHTOKEN` | - | 容器内 ngrok 认证 token（仅 `NGROK=true` 时有效） |
| `NGROK_URL` | - | ngrok 固定域名，如 `https://your-subdomain.ngrok.dev` |
| `BASE_URL` | `https://api.deepseek.com` | 上游 DeepSeek API 地址 |
| `MODEL` | `deepseek-v4-pro` | 请求未带 model 时的回退模型 |
| `VERBOSE` | `false` | 是否输出详细请求日志 |
| `MYSQL_HOST` | `mysql` | MySQL 主机 |
| `MYSQL_PORT` | `3306` | MySQL 端口 |
| `MYSQL_USER` | `zhang` | MySQL 用户 |
| `MYSQL_PASSWORD` | `123456` | MySQL 密码 |
| `MYSQL_DATABASE` | `ds-proxy` | MySQL 数据库 |

首次启动时，`docker-entrypoint.sh` 会在 `DATA_DIR` 下自动生成 `config.yaml`。后续可直接编辑该文件，或通过挂载自定义配置：

```bash
docker run --rm -d \
  --name deepseek-proxy \
  -p 9000:9000 \
  -v ./my-config.yaml:/data/config.yaml \
  -v deepseek-proxy-data:/data \
  deepseek-cursor-proxy:latest
```

## 常用操作

```bash
# 查看日志
docker logs -f deepseek-proxy

# 健康检查
curl http://localhost:9000/healthz

# 本地调试（无需 Cursor）
docker run --rm -p 9000:9000 deepseek-cursor-proxy:latest

# 清空 reasoning 缓存
docker run --rm \
  -v deepseek-proxy-data:/data \
  deepseek-cursor-proxy:latest \
  --clear-reasoning-cache
```

## 部署到远程服务器

若将容器部署在有公网 IP 的服务器上，可关闭 ngrok，由 Nginx / Caddy 等反向代理提供 HTTPS：

```bash
docker run --rm -d \
  --name deepseek-proxy \
  -p 127.0.0.1:9000:9000 \
  -v deepseek-proxy-data:/data \
  -e NGROK=false \
  deepseek-cursor-proxy:latest
```

然后将反向代理的 upstream 指向 `127.0.0.1:9000`，Cursor Base URL 填写 `https://your-domain.com/v1`。

## 生产环境注意事项

1. **持久化**：reasoning 缓存存于 MySQL；`/data` volume 仅保留 `config.yaml`
2. **密钥**：DeepSeek API Key 由 Cursor 请求头传入，无需写入镜像；ngrok token 通过环境变量注入
3. **日志**：应用日志输出到 stdout，使用 `docker logs` 查看
4. **健康检查**：镜像内置 `GET /healthz` 探活
5. **资源**：单容器单进程 HTTP 服务，通常 256MB 内存即可满足个人使用
