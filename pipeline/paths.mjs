// 产线的数据都在哪。**只在这一个地方写**：搬数据改环境变量就行，不用满仓库找路径。
//
// 代码和资产分家：代码是这个仓库，资产（factory、library、uploads、createhub）在 INFOHUB_STORE，
// 默认仓库里的 ./store，和 docker-compose 的默认值一致。
import os from 'node:os';
import path from 'node:path';

const HOME = os.homedir();

/** 这个仓库的根目录。 */
export const REPO = path.resolve(import.meta.dirname, '..');

/** InfoHub 的资产目录，和 docker-compose 里的 INFOHUB_STORE 是同一个。 */
let storeDefault = path.join(REPO, 'store');
// oss:private-begin
storeDefault = path.join(HOME, 'Project/Store/infohub');
// oss:private-end
export const STORE = process.env.INFOHUB_STORE || storeDefault;

/** 内容工厂的五个阶段（1-稿件 … 5-已发布，外加 _旧版）。原来在同步树的 内容工厂/。 */
export const FACTORY = process.env.CF_FACTORY || path.join(STORE, 'factory');

/** 素材库：机器自己维护的教程素材（上游仓库的检出、每天搜来的网络教程）。 */
export const LIBRARY = process.env.CF_LIBRARY || path.join(STORE, 'library');
/** 每天搜来的网络教程。 */
export const WEB_ROOT = process.env.WB_WEB || path.join(LIBRARY, '网络教程');
// oss:private-begin
/** github.com/AlephAITech/WorkBuddyGuide 的检出（原同步树 WorkBuddy教程素材/）。没有 LICENSE，不进任何仓库。 */
export const GUIDE_ROOT = process.env.WB_GUIDE || path.join(LIBRARY, 'WorkBuddyGuide');
// oss:private-end

/** 网页上传的素材包，一包一个目录：<id>/meta.json + 文件。api 容器可写挂载的就是这里。 */
export const UPLOADS = process.env.CF_UPLOADS || path.join(STORE, 'uploads');

// oss:private-begin
/** 同步树。只读：人工整理的素材（官方资料库、已发过的教程稿）还放在这里。 */
export const TRANSFER = process.env.TRANSFER_HOME || path.join(HOME, 'Backups/Transfer_home');
export const WB_DOCS = process.env.CF_WB_DOCS || path.join(TRANSFER, 'WorkBuddy教程');
// oss:private-end


/**
 * 工作台「文件」页的根目录 → 宿主机上的真实路径。和 backend/app/api/workbench.py 的 FILE_ROOTS
 * 是同一张表（那边是容器里的挂载点）。文件做视频的任务只记 {root, path}，出片时按这里找文件。
 */
export const FILE_ROOTS = {
  uploads: UPLOADS,
  library: LIBRARY,
  factory: FACTORY,
  // oss:private-begin
  wb: WB_DOCS,
  // oss:private-end
};

/** 日志里给人看的短路径：在资产目录里就相对资产目录，否则原样。 */
export function show(p) {
  const r = path.relative(STORE, p);
  return r && !r.startsWith('..') && !path.isAbsolute(r) ? r : p;
}
