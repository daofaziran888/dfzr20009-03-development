# 非遗工坊传承平台

非遗传承人、大师和学员在工坊传承平台中管理谱系关系、技艺步骤与授徒考核，确保手工技艺按代际脉络完整传承。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/views/ReviewBoardView.vue    评级申报证据看板（送审/受理/签结论）
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/routers/review_board.py  证据看板：送材料、受理轮次、签结论
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 工坊名录 | `workshop` | 工坊 | 工坊名称、所属流派、创办年份 |
| 谱系脉络 | `lineage` | 谱系节点 | 师承关系、代际层数、入门年份 |
| 技艺步骤 | `technique` | 技艺条目 | 工序名称、使用工具、标准时长 |
| 授徒记录 | `apprentice` | 授徒档案 | 学员姓名、入门时间、所学技艺 |
| 作品收录 | `artifact` | 作品 | 作品名称、创作年份、所用技法 |
| 展览排期 | `exhibition` | 展项 | 展览名称、展期起止、参展作品 |
| 评级申报 | `review` | 申报材料 | 申报级别、技艺类别、推荐单位 |
| 传承经费 | `funding` | 经费记录 | 拨款来源、金额、用途说明 |
| 培训课程 | `training` | 课程 | 课程名称、授课师傅、学时安排 |
| 考核评估 | `assessment` | 考核记录 | 考核项目、参评学员、评分结果 |
| 媒体报道 | `media` | 报道记录 | 媒体名称、报道标题、发布时间 |
| 档案归档 | `archive` | 档案 | 档案分类、存放位置、密级标识 |
| 交流访问 | `exchange` | 交流记录 | 来访单位、交流主题、接待日期 |
| 技艺对比 | `comparison` | 对比记录 | 对比对象、差异要点、参考流派 |
| 原料采购 | `material` | 采购记录 | 原料名称、产地来源、采购数量 |
| 工具养护 | `tool_maintenance` | 养护记录 | 工具名称、养护方式、养护周期 |
| 成果发布 | `publish` | 发布记录 | 成果类型、发布平台、发布日期 |
| 社区推广 | `community` | 推广活动 | 活动名称、受众群体、举办日期 |

## 评级证据看板（`/review-board`）

申报人在证据看板把本学员名下「已通过且未撤回」的考评作为指定材料送交评议席，评议席按轮次受理并签结论。规则：

- 一次有效送审开一轮（`review_round`），材料以送审记录挂在轮次下；同名学员的通过考评按 `apprentice_id` 隔离，不能互相用作申报材料。
- 轮次状态为 `待受理 → 已受理 → 已定案`。关联考评被监考人撤回时，未签结论的已受理轮次退回待受理、材料标记失效、申报进入「待补材料」；申请人补送新材料后恢复，但须重新受理才能签结论。
- 签结论在服务端逐张复检考评实时状态，撤回成绩一律拒签；一张申报只能有一个已定案轮次，定案时冻结实际使用的评分快照，之后即使考评再撤回也能打开当时的评分结果。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
