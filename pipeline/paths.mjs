// 产线的数据都在哪。**只在这一个地方写**：搬数据改环境变量就行，不用满仓库找路径。
//
// 2026-10-03 起的分工（AGENTS.md「项目与资产分家」）：
//   代码    ~/Project/infohub（这个仓库）
//   资产    ~/Project/Store/infohub/{factory, library, uploads, createhub}
//   同步树  ~/Backups/Transfer_home 只当收件箱：人往里放素材，产线**不在里面跑、不往里写**
//
// 之前这些脚本住在同步树的 tools/ 下，用 `path.resolve(import.meta.dirname, '../..')`
// 当根目录拼出 内容工厂/、WorkBuddy教程素材/……——Windows 那端动一下，服务器上正在跑的
// 东西就被改了（2026-09-15 sau 就是这么被同步删掉的）。
import os from 'node:os';
import path from 'node:path';

const HOME = os.homedir();

/** 这个仓库的根目录。 */
export const REPO = path.resolve(import.meta.dirname, '..');

/** InfoHub 的资产目录，和 docker-compose 里的 INFOHUB_STORE 是同一个。 */
export const STORE = process.env.INFOHUB_STORE || path.join(HOME, 'Project/Store/infohub');

/** 内容工厂的五个阶段（1-稿件 … 5-已发布，外加 _旧版）。原来在同步树的 内容工厂/。 */
export const FACTORY = process.env.CF_FACTORY || path.join(STORE, 'factory');

/** 素材库：机器自己维护的教程素材（上游仓库的检出、每天搜来的网络教程）。 */
export const LIBRARY = process.env.CF_LIBRARY || path.join(STORE, 'library');
/** github.com/AlephAITech/WorkBuddyGuide 的检出（原同步树 WorkBuddy教程素材/）。没有 LICENSE，不进任何仓库。 */
export const GUIDE_ROOT = process.env.WB_GUIDE || path.join(LIBRARY, 'WorkBuddyGuide');
/** 每天 07:00 搜来的网络教程（原同步树 WorkBuddy教程/网络教程/）。 */
export const WEB_ROOT = process.env.WB_WEB || path.join(LIBRARY, '网络教程');

/** 网页上传的素材包，一包一个目录：<id>/meta.json + 文件。api 容器可写挂载的就是这里。 */
export const UPLOADS = process.env.CF_UPLOADS || path.join(STORE, 'uploads');

/** 同步树。只读：人工整理的素材（官方资料库、已发过的教程稿）还放在这里。 */
export const TRANSFER = process.env.TRANSFER_HOME || path.join(HOME, 'Backups/Transfer_home');
export const WB_DOCS = path.join(TRANSFER, 'WorkBuddy教程');

/** 老出片引擎 tuoken：发布产物在 current/，内容（选题池、分发清单、成片）在 content/。 */
export const TUOKEN_HOME = process.env.TUOKEN_ROOT || path.join(HOME, 'tuoken');
export const TUOKEN_CODE = path.join(TUOKEN_HOME, 'current');
export const TUOKEN_CONTENT = process.env.TUOKEN_CONTENT || path.join(TUOKEN_HOME, 'content');

/**
 * 工作台「文件」页的根目录 → 宿主机上的真实路径。和 backend/app/api/workbench.py 的 FILE_ROOTS
 * 是同一张表（那边是容器里的挂载点）。文件做视频的任务只记 {root, path}，出片时按这里找文件。
 */
export const FILE_ROOTS = {
  uploads: UPLOADS,
  library: LIBRARY,
  factory: FACTORY,
  wb: WB_DOCS,
  tuoken: TUOKEN_CONTENT,
};

/** 日志里给人看的短路径：在资产目录里就相对资产目录，否则原样。 */
export function show(p) {
  const r = path.relative(STORE, p);
  return r && !r.startsWith('..') && !path.isAbsolute(r) ? r : p;
}
