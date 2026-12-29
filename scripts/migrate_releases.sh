#!/usr/bin/env bash
# คัดลอก release ทั้งหมดของฐานข้อมูลจาก repository สาธารณะไปยัง repository ข้อมูลแบบ private (รันซ้ำได้: ข้ามไฟล์ที่มีแล้ว)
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
  have="$(gh release view "$tag" -R "$DST" --json assets -q '.assets[].name' | sort)"
  todo="$(comm -23 <(gh release view "$tag" -R "$SRC" --json assets -q '.assets[].name' | sort) <(echo "$have"))"
  n=$(printf '%s' "$todo" | grep -c . || true)
  echo "$tag: ต้องคัดลอก $n ไฟล์"
  [ "$n" -eq 0 ] && continue
  printf '%s\n' "$todo" | while read -r f; do
    gh release download "$tag" -R "$SRC" -p "$f" -D "$TMP" --clobber
    gh release upload "$tag" "$TMP/$f" -R "$DST" --clobber
    rm -f "${TMP:?}/$f"
  done
done

echo "ตรวจจำนวนไฟล์:"
for tag in $(gh release list -R "$SRC" --limit 500 --json tagName -q '.[].tagName'); do
  a=$(gh release view "$tag" -R "$SRC" --json assets -q '.assets|length'); b=$(gh release view "$tag" -R "$DST" --json assets -q '.assets|length')
  echo "$tag $a → $b $([ "$a" = "$b" ] && echo ✅ || echo ❌)"
done
