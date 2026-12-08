"""QF310 / Hikvision-compatible ISAPI zone temperature CSV logger."""
import csv
import json
import math
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

import requests
from requests.auth import HTTPDigestAuth

# --- 사용자 환경 설정 ---
HOST = "192.168.0.200"
USERNAME = "admin"
PASSWORD = "ceno#2026"
CHANNEL = 1
SESSION_ID = 1
INTERVAL_SECONDS = 1  # 1초마다 저장
OUTPUT = Path(__file__).with_name("QF310_20zones_max_temperature.csv")
# ------------------------

FIELDNAMES = ["timestamp"] + [f"ID{i}_max_C" for i in range(1, 21)]
URLS = [
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/{SESSION_ID}/rulesTemperatureInfo?format=json",
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/{SESSION_ID}/rulesTemperatureInfo",
]


def extract_from_json(obj):
    found = {}

    def walk(item):
        if isinstance(item, dict):
            if "id" in item and "maxTemperature" in item:
                try:
                    index = int(item["id"])
                    value = float(item["maxTemperature"])
                    if 1 <= index <= 20 and math.isfinite(value):
                        found[index] = value
                except (ValueError, TypeError):
                    pass
            for value in item.values():
                walk(value)
        elif isinstance(item, list):
            for value in item:
                walk(value)

    walk(obj)
    return found


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def extract_from_xml(payload):
    root = ET.fromstring(payload)
    found = {}
    for elem in root.iter():
        if local_name(elem.tag) != "ThermometryRulesTemperatureInfo":
            continue
        values = {local_name(child.tag): child.text for child in elem}
        if "id" not in values or "maxTemperature" not in values:
            continue
        try:
            index = int(values["id"])
            value = float(values["maxTemperature"])
            if 1 <= index <= 20 and math.isfinite(value):
                found[index] = value
        except (TypeError, ValueError):
            pass
    return found


def fetch_temperatures(session, auth):
    failures = []
    for url in URLS:
        try:
            res = session.get(
                url,
                auth=auth,
                timeout=3,
                headers={"Accept": "application/json, application/xml"},
                allow_redirects=False,
            )
            if res.status_code != 200:
                failures.append(f"HTTP {res.status_code} ({url.split('/ISAPI/')[-1]})")
                continue

            body = res.content.lstrip()
            if body.startswith((b"{", b"[")):
                data = extract_from_json(res.json())
            elif body.startswith(b"<") or body.startswith(b"\xef\xbb\xbf<"):
                data = extract_from_xml(res.content)
            else:
                failures.append("알 수 없는 응답 형식")
                continue

            if data:
                return data
            failures.append("응답에 id/maxTemperature 데이터 없음")
        except (requests.RequestException, json.JSONDecodeError, ET.ParseError) as exc:
            failures.append(str(exc))

    raise RuntimeError("; ".join(failures))


def main():
    print("QF310: 20개 구역 최고 온도 CSV 로거 시작")
    print(f"대상 카메라: {HOST} | 주기: {INTERVAL_SECONDS}초 | 저장 파일: {OUTPUT}")

    auth = HTTPDigestAuth(USERNAME, PASSWORD)

    with requests.Session() as session:
        try:
            first = fetch_temperatures(session, auth)
        except RuntimeError as err:
            print("\n[연결/응답 실패] 이 카메라에서 rulesTemperatureInfo 응답을 받지 못했습니다.")
            print("상세 내용:", err)
            return

        print(f"연결 확인 완료 ({len(first)}/20개 구역): {sorted(first)}")
        if len(first) < 20:
            print("참고: 일부 ID가 반환되지 않아 해당 칸은 공란으로 저장됩니다.")

        is_new = not OUTPUT.exists() or OUTPUT.stat().st_size == 0
        with OUTPUT.open("a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as fp:
            writer = csv.DictWriter(fp, fieldnames=FIELDNAMES)
            if is_new:
                writer.writeheader()

            def write_row(values):
                ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                row = {"timestamp": ts}
                row.update({f"ID{i}_max_C": values.get(i, "") for i in range(1, 21)})
                writer.writerow(row)
                fp.flush()

                preview = ", ".join(f"ID{k}:{values[k]}°C" for k in sorted(values)[:4])
                print(f"[{ts}] {len(values)}/20개 저장 완료 ({preview} ...)")

            print("기록 중... 중지하려면 PyCharm 정지 버튼(■) 또는 Ctrl+C를 누르세요.\n")
            try:
                while True:
                    t_start = time.monotonic()
                    try:
                        write_row(fetch_temperatures(session, auth))
                    except RuntimeError as err:
                        print(f"[{datetime.now().strftime('%H:%M:%S')}] 읽기 오류(건너뜀):", err)

                    elapsed = time.monotonic() - t_start
                    time.sleep(max(0.0, INTERVAL_SECONDS - elapsed))
            except KeyboardInterrupt:
                print("\n중지되었습니다. 저장된 파일:", OUTPUT)


if __name__ == "__main__":
    main()