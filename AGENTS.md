# ErisPulse-ModuleRepo 开发事项

你必须遵守以下规则：

## 协议与兼容
- 1. packages.json 是 ErisPulse 商店唯一索引数据源：四容器 modules/adapters/drivers/clis；条目字段（package/version/author/description/min_sdk_version/repository/category 等）不得改名或改语义
- 2. 版本以 PyPI 最新为准，经 .github/scripts/update_packages.py 遍历四容器更新；不得手工改版本号绕过脚本
- 3. 落盘必须经 packages_lib.write_packages（条目排序与字段顺序稳定），禁止直接 json.dump 重写
- 4. min_sdk_version 记录组件声明的最低框架版本，回填不得遗漏；category 取值来自 categories 映射表
- 5. compat-matrix.json 与 scripts/compat_matrix.py 为包×SDK 兼容矩阵 harness：增量检测、无变更不跑；矩阵口径不得替换

## 代码与测试
- 6. 脚本分两处：.github/scripts/（update_packages/handle_submission/handle_management/packages_lib）与 scripts/（compat_matrix）；行为参数集中定义，不散落硬编码
- 7. 修 bug 先有红测试；测试离线运行，禁止真实网络请求与读取用户 config（网络探测函数打桩）
- 8. GitHub API 调用带超时与失败留痕，异常不得静默吞掉

## 文档与发布
- 9. 消费端数据源顺序：erisdev.com/packages.json（官网代理）为主 + 本仓 2x raw 兜底；两 URL 同源同内容，不得删除或降级官网代理
- 10. README 分语言（英 README.md + 中 README.zh-CN.md + 繁中/日/俄），简洁事实式
- 11. 2x 为保护分支：变更走 PR 过 lint-test 门禁后合并；每日 bot 版本更新提交带 [skip ci]，bot 提交主题双语、无 emoji

## 提交信息
- 12. 一行主题：Conventional Commits 类型前缀 + 中文概述；禁括号副标题、禁过程状态注记；细节归 CHANGELOG