# TaskNexus Official Plugin Registry

本仓库集中维护 TaskNexus 公开官方插件索引 `registry.json`。各插件的 `.tnpkg` 构建产物托管于各自 GitHub 仓库的 **Releases** 中，本仓库仅记录元数据、版本列表、下载 URL 与 SHA256 摘要。

## 在 TaskNexus 平台中接入本注册源

进入 **插件管理 → 注册源 → 新增注册源**：

- **名称**：`TaskNexus 官方插件源`
- **索引 URL**：
  `https://raw.githubusercontent.com/TaskNexus/tasknexus-plugin-registry/main/registry.json`
- **认证方式**：`无认证（NONE）`

## 注册新插件或发布新版本

1. 在目标插件仓库打标签并发布 GitHub Release，将打包好的 `dist/<package>-<version>.tnpkg` 作为 Release 附件上传。
2. 使用脚本更新本仓库 `registry.json` 并提交推送：
   ```bash
   python scripts/register_plugin.py \
     --manifest /path/to/plugin/plugin.json \
     --archive /path/to/plugin/dist/<package>-<version>.tnpkg \
     --download-url "https://github.com/TaskNexus/<repo>/releases/download/v<version>/<package>-<version>.tnpkg" \
     --changelog "本次更新说明"
   ```
3. 在 TaskNexus 平台「插件管理 → 注册源」点击 **同步**，即可在「插件市场」在线安装或升级至最新版本。
