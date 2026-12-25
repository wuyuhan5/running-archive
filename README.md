# RUNNING ARCHIVE · 个人跑步记录与训练指导站

浅色极简风格的个人 Apple Watch 跑步数据可视化与训练处方静态站点，支持 GitHub Pages 零成本部署与 Strava 自动增量同步。

## 文件说明
- `index.html`：前端页面本体（自动读取同目录下的 `data.json` 与 `notes.json`，内置「下一次跑步 · 训练处方」与半马进阶引擎）
- `data.json`：跑步历史数据（**默认已裁剪每条轨迹首尾各 200 米以保护住址隐私**）
- `notes.json`：跑鞋与体感备注存档文件（可在网页详情抽屉中一键导出并覆盖本文件）
- `sync_strava.py`：零依赖 Strava 自动增量同步脚本（配合 GitHub Actions 每天定时拉取最新跑步并合并进 `data.json`）
- `.github/workflows/sync-strava.yml`：GitHub Actions 定时同步工作流（北京时间每天 23:00 与 05:00 自动运行，也支持手动触发）
- `build_data.py`：零依赖 Python 3 Apple Health 导出包解析脚本（用于定期补全触地时间、垂直振幅、VO₂ Max 等进阶指标）

## 方案 A：Strava 自动增量同步（推荐日常使用）
1. 在 iPhone 安装 **Strava** App，进入「设置 → 关联其他服务 → 健康（Apple Health）」，开启自动上传锻炼。
2. 登录网页版 [Strava API 设置](https://www.strava.com/settings/api) 创建一个应用（Authorization Callback Domain 填 `localhost`），拿到 `Client ID` 和 `Client Secret`，并按 OAuth 授权拿到带 `activity:read_all` 权限的 `Refresh Token`。
3. 打开本 GitHub 仓库的 **Settings → Secrets and variables → Actions → New repository secret**，添加以下 3 个 Secret：
   - `STRAVA_CLIENT_ID`
   - `STRAVA_CLIENT_SECRET`
   - `STRAVA_REFRESH_TOKEN`
4. 进入仓库顶部的 **Actions → Sync Strava Runs → Run workflow** 手动触发一次测试；之后每天北京时间 23:00 和 05:00 会自动同步最新跑步并刷新网页。

## 方案 B：Apple Health 手动全量更新（补全跑姿与 VO₂ Max）
1. 在 iPhone「健康」App → 右上角头像 → **导出所有健康数据**，将 `导出.zip` 传到电脑。
2. 在本仓库目录打开终端，运行：
   ```bash
   python3 build_data.py ~/Downloads/导出.zip
   ```
3. 将新生成的 `data.json` 推送或拖拽覆盖上传到 GitHub 即可。

## 本地预览提示
```bash
python3 -m http.server 8080
```
浏览器打开 `http://localhost:8080` 即可预览。
