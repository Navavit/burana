#!/usr/bin/env bash
# คัดลอก release ทั้งหมดของฐานข้อมูลจาก repository สาธารณะไปยัง repository ข้อมูลแบบ private (รันซ้ำได้: ข้ามไฟล์ที่ชื่อและขนาดตรงกันแล้ว)
#   scripts/migrate_releases.sh Navavit/burana Navavit/burana-data
# ไม่ลบอะไรจากต้นทาง — การลบ release สาธารณะทำแยกหลังตรวจครบแล้ว (docs/API.md ขั้นปิด)
set -euo pipefail
SRC="${1:?ต้นทาง owner/repo}"; DST="${2:?ปลายทาง owner/repo}"
TMP="$(mktemp -d)"; trap 'rm -rf "${TMP:?}"' EXIT

for tag in $(gh release list -R "$SRC" --limit 500 --json tagName -q '.[].tagName'); do
  title="$(gh release view "$tag" -R "$SRC" --json name -q .name)"
  pre="$(gh release view "$tag" -R "$SRC" --json isPrerelease -q .isPrerelease)"
  gh release view "$tag" -R "$DST" >/dev/null 2>&1 || \
    gh release create "$tag" -R "$DST" --title "$title" --notes "คัดลอกจาก $SRC" $([ "$pre" = true ] && echo --prerelease)
  # เทียบชื่อ+ขนาด: ไฟล์ที่ถูกเขียนทับในชื่อเดิม (manifest, ไฟล์รวมรายเดือน) จะถูกคัดลอกใหม่ด้วย
  have="$(gh release view "$tag" -R "$DST" --json assets -q '.assets[]|"\(.name)\t\(.size)"' | sort)"
  todo="$(comm -23 <(gh release view "$tag" -R "$SRC" --json assets -q '.assets[]|"\(.name)\t\(.size)"' | sort) <(echo "$have") | cut -f1)"
  n=$(printf '%s' "$todo" | grep -c . || true)
  echo "$tag: ต้องคัดลอก $n ไฟล์"
  [ "$n" -eq 0 ] && continue
  # ดาวน์โหลดทั้ง release ในครั้งเดียว (gh โหลดขนานให้) แล้วอัปโหลดเฉพาะที่ขาด ครั้งละ 20 ไฟล์
  mkdir -p "$TMP/$tag"
  gh release download "$tag" -R "$SRC" -D "$TMP/$tag" --clobber
  printf '%s\n' "$todo" | sed "s|^|$TMP/$tag/|" | tr '\n' '\0' | xargs -0 -n 20 gh release upload "$tag" -R "$DST" --clobber
  rm -rf "${TMP:?}/$tag"
done

echo "ตรวจจำนวนไฟล์:"
for tag in $(gh release list -R "$SRC" --limit 500 --json tagName -q '.[].tagName'); do
  a=$(gh release view "$tag" -R "$SRC" --json assets -q '.assets|length'); b=$(gh release view "$tag" -R "$DST" --json assets -q '.assets|length')
  echo "$tag $a → $b $([ "$a" = "$b" ] && echo ✅ || echo ❌)"
done
