#!/usr/bin/env bash
# 把 ops/systemd/ 里的单元装进 ~/.config/systemd/user 并 daemon-reload。
#
#   bash ops/install-units.sh          装好、重载，打印每个定时器现在的状态
#
# **只动「常驻、不花钱」的那几个**（ALWAYS_ON）：没开的给它开起来，开着的重启一下读新文件。
# 出片、写稿这些花钱的定时器一个都不碰——开着的照样开着（下一次触发就读新文件），
# 停着的照样停着。2026-09-27 用户让停的那 7 个，没点头就别开。
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HOME/.config/systemd/user"
# beatreel 先起：工作台助手一启动就去查它的状态，顺序反了第一份状态就是「连不上」，要等 10 分钟才刷新。
# 日报由 worker 里的代理写（2026-10-09），pi 那条路和 infohub-report.timer 2026-10-10 删了。
ALWAYS_ON=(infohub-system-status.timer beatreel.service infohub-ops.service)

mkdir -p "$DEST" "$HERE/../logs"
stamp=$(date +%Y%m%d-%H%M%S)
for f in "$HERE"/systemd/*.service "$HERE"/systemd/*.timer; do
  name=$(basename "$f")
  if [ -f "$DEST/$name" ] && ! cmp -s "$f" "$DEST/$name"; then
    cp "$DEST/$name" "$DEST/$name.bak-$stamp"
    echo "更新 $name（旧的留在 $name.bak-$stamp）"
  elif [ ! -f "$DEST/$name" ]; then
    echo "新装 $name"
  fi
  cp "$f" "$DEST/$name"
done
systemctl --user daemon-reload

for u in "${ALWAYS_ON[@]}"; do
  systemctl --user enable "$u" >/dev/null 2>&1 || true
  systemctl --user restart "$u"
  echo "常驻 $u：$(systemctl --user is-active "$u")"
done

echo
echo "其余定时器（没动）："
for f in "$HERE"/systemd/*.timer; do
  t=$(basename "$f")
  case " ${ALWAYS_ON[*]} " in *" $t "*) continue ;; esac
  echo "  $t  $(systemctl --user is-active "$t")"
done
