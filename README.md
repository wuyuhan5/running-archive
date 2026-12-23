# RUNNING ARCHIVE · 个人跑步记录站

浅色极简风格的个人 Apple Watch 跑步数据可视化静态站点，支持 GitHub Pages 零成本部署。

## 文件说明
- `index.html`：前端页面本体（自动读取同目录下的 `data.json` 与 `notes.json`）
- `data.json`：已从你的 Apple Health 导出包解析好的跑步数据（**默认已裁剪每条轨迹首尾各 200 米以保护住址隐私**）
- `notes.json`：跑鞋与体感备注存档文件（可在网页详情抽屉中一键导出并覆盖本文件）
- `build_data.py`：零依赖 Python 3 数据更新脚本

## 首次部署到 GitHub Pages
1. 在 GitHub 新建一个 **Public** 仓库（例如 `running-archive`）。
2. 将本压缩包解压后的全部文件上传到仓库根目录。
3. 打开仓库 **Settings → Pages**，Source 选 **Deploy from a branch**，分支选 `main`、目录选 `/ (root)`，点击 **Save**。
4. 等待 1–2 分钟即可通过 `https://<你的用户名>.github.io/running-archive/` 访问。

## 日后如何更新跑步数据
1. 在 iPhone「健康」App → 右上角头像 → **导出所有健康数据**，将 `导出.zip` 传到电脑。
2. 在本仓库目录打开终端，运行：
   ```bash
   python3 build_data.py ~/Downloads/导出.zip
   ```
   - 如需调整首尾隐私裁剪距离（例如 300 米，或 0 表示不裁剪）：
     ```bash
     python3 build_data.py ~/Downloads/导出.zip --trim-meters 300
     ```
3. 将新生成的 `data.json` 推送或拖拽覆盖上传到 GitHub，约 1 分钟后线上页面自动刷新。

## 本地预览提示
由于浏览器安全限制，直接双击 `index.html` 无法读取本地 `data.json`。如需在电脑本地预览，请在目录中运行：
```bash
python3 -m http.server 8080
```
然后浏览器打开 `http://localhost:8080` 即可。
