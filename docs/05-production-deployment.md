# 生产环境一键部署与运维手册 (Docker Compose)

本文档面向医院信息科或项目负责人，提供基于 **Docker Compose（PostgreSQL 16 + FastAPI/OR-Tools + Nginx）** 的一键上线、升级、备份与排障指南。

---

## 1. 服务器最低配置要求

- **操作系统**：Linux（Ubuntu 22.04+ / CentOS / Rocky / 银河麒麟 / 统信 UOS）或 Windows Server（支持 Docker）
- **硬件规格**：2 核 CPU / 4 GB 内存 / 20 GB 磁盘（即可流畅支撑单院 5~10 个病区高频并发排班）
- **基础软件**：已安装 `Docker` 与 `Docker Compose` 插件（`docker compose version` 可正常输出）

---

## 2. 四步一键上线部署

### 第 1 步：拉取代码
```bash
git clone https://github.com/xxzzh/nurse-schedule.git
cd nurse-schedule
```

### 第 2 步：创建并修改生产环境配置 `.env`
```bash
cp .env.example .env
vim .env
```
**务必修改以下三项生产配置**：
- `POSTGRES_PASSWORD`：数据库强密码
- `JWT_SECRET`：32 位以上随机密钥（可用 `openssl rand -hex 32` 生成）
- `APP_PORT`：对外访问端口（如 `80` 或 `8080`）

### 第 3 步：一键构建并后台启动
```bash
docker compose up -d --build
```
系统会自动编排启动以下 3 个容器（带健康检查与自动重启）：
- `nurse_schedule_db`：PostgreSQL 16 数据库（持久化卷 `pg_data`）
- `nurse_schedule_backend`：FastAPI + Google OR-Tools CP-SAT 排班/重排/审查引擎
- `nurse_schedule_frontend`：Nginx 托管前端静态包并反向代理 `/api/` 与 `/ws/` 实时通道

### 第 4 步：验收访问
```bash
docker compose ps
```
确认 3 个容器均为 `Up (healthy)` 后，在浏览器打开：
- 业务工作台与医院 App 视图：`http://<服务器IP>:<APP_PORT>/`
- 后端健康检查：`http://<服务器IP>:<APP_PORT>/api/v1/health`

---

## 3. 日常升级、日志与数据库备份

### 平滑升级新版本（完全保留已有排班与护士数据）
```bash
cd nurse-schedule
git pull origin main
docker compose up -d --build
```

### 查看实时运行日志
```bash
docker compose logs -f backend
docker compose logs -f frontend
```

### 数据库一键备份与恢复（建议配置每日凌晨定时任务）
```bash
# 导出 SQL 备份文件
docker exec nurse_schedule_db pg_dump -U nurse_admin nurse_schedule > backup_$(date +%Y%m%d_%H%M%S).sql

# 如需从备份恢复
cat backup_20270101_020000.sql | docker exec -i nurse_schedule_db psql -U nurse_admin -d nurse_schedule
```

---

## 4. 医院内网安全与 HTTPS 接入建议

1. **HTTPS 证书**：部分手机端 WebView 及浏览器在非 `localhost` 环境下调用「中文动态语音播报」需要 HTTPS；建议在医院统一入口 Nginx / 网关层配置内网 HTTPS 证书，反向代理转发至本服务的 `APP_PORT`（注意透传 `Upgrade` 与 `Connection` 头以保持 WebSocket 实时推送）。
2. **接入医院掌上 App 单点登录（SSO）**：将医院 App 图标指向 `https://<院内域名>/`，对接 [`/api/v1/auth/sso-exchange`](../backend/app/api/auth.py) 替换为医院 OIDC / 统一认证中心验签即可实现免密进入。
3. **生产安全加固**：正式交付科室后，请第一时间修改默认管理员密码，并在医院正式使用时关闭或禁用演示账号列表接口。
