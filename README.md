# 记忆心

![version](https://img.shields.io/badge/version-v1.2.2-blue)
![AstrBot](https://img.shields.io/badge/AstrBot-4.x-orange)
![Python](https://img.shields.io/badge/Python-3.8%2B-green)
![license](https://img.shields.io/badge/license-MIT-lightgrey)

> **仓库地址**：`https://github.com/fangkuaixiong/astrbot_plugin_private_memory_bridge`

本插件读取您 astrbot 的对话私聊记录，让您的陪伴角色（最爱的虚拟人物）想起记忆插件中没记的事情，哪怕记忆中微不足道的小事。

插件通过 AstrBot 自带的会话数据，把您和陪伴角色从前聊过的相关内容，在对话时悄悄带回它眼前。一些它自己记忆里没有的小事、旧话、当时随口说的细节，都能被重新提起，让陪伴更连贯、更像一直记得您。

无需修改 AstrBot 核心文件，也不依赖额外数据库服务；本地历史使用插件数据目录中的 SQLite 文件保存。插件同时提供本地检索、模型检索、自定义关键词等多种方式，默认使用本地检索，不额外消耗模型调用。

搭配建议：本插件也可以单独当记忆插件使用，也可配合其它记忆插件一起使用

温馨提示： 本插件依赖 astrbot 数据与日志的对话私聊，如果您删除了私聊历史记录，本插件将无法读取到过去的内容，也就无法为您提供服务（已经导到本插件的聊天记录不受任何影响）。

如果 AstrBot 后续版本更新导致插件出现兼容性问题，我们也会持续跟进适配。

如有问题或建议，欢迎前往 GitHub 反馈！
