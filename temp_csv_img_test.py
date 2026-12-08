"""QF310 / Hikvision-compatible ISAPI zone temperature CSV + radiometric JPEG logger."""
import csv
import json
import math
import re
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
INTERVAL_SECONDS = 1          # 1초마다 온도 + 방사측정 이미지 저장
SAVE_IMAGES = True            # 방사측정 이미지 동시 저장 여부
SAVE_RADIOMETRIC_BIN = False  # 픽셀별 원본 온도 바이너리(.bin)도 별도 저장할지 여부
IMAGE_EVERY_N_SEC = 1         # 이미지 저장 간격 (1이면 매 초, 5면 5초마다)

BASE_DIR = Path(__file__).resolve().parent
OUTPUT = BASE_DIR / "QF310_20zones_max_temperature.csv"
IMAGE_DIR = BASE_DIR / "radiometric_images"
# ------------------------

FIELDNAMES = ["timestamp", "image_file"] + [f"ID{i}_max_C" for i in range(1, 21)]

TEMP_URLS = [
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/{SESSION_ID}/rulesTemperatureInfo?format=json",
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/{SESSION_ID}/rulesTemperatureInfo",
]

RADIOMETRIC_URLS = [
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/jpegPicWithAppendData?format=json",
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/jpegPicWithAppendData",
    f"http://{HOST}/ISAPI/Thermal/channels/{CHANNEL}/thermometry/{SESSION_ID}/jpegPicWithAppendData?format=json",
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
    for url in TEMP_URLS:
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


def parse_radiometric_response(res):
    """multipart 또는 단일 바이너리 응답에서 JPEG 바이트와 부가 방사측정 데이터를 분리."""
    content = res.content
    ctype = res.headers.get("Content-Type", "")

    # 1) 직접 JPEG로 오는 경우
    if content.startswith(b"\xff\xd8"):
        eoi = content.find(b"\xff\xd9")
        if eoi != -1:
            return content[: eoi + 2], content[eoi + 2 :]
        return content, b""

    # 2) multipart/form-data 응답에서 JPEG 파트와 방사측정 바이너리 파트 추출
    boundary_match = re.search(r"boundary=([^\s;]+)", ctype, re.IGNORECASE)
    if boundary_match:
        boundary = boundary_match.group(1).strip('"').encode("ascii", errors="ignore")
        parts = content.split(b"--" + boundary)
        jpeg_bytes = None
        append_bytes = b""
        for part in parts:
            if b"\r\n\r\n" not in part:
                continue
            header_raw, body = part.split(b"\r\n\r\n", 1)
            body = body.rstrip(b"\r\n")
            if body.endswith(b"--"):
                body = body[:-2].rstrip(b"\r\n")

            if body.startswith(b"\xff\xd8") or b"image/jpeg" in header_raw.lower():
                jpeg_bytes = body
            elif b"application/octet-stream" in header_raw.lower():
                append_bytes = body
        if jpeg_bytes:
            return jpeg_bytes, append_bytes

    # 3) 바이너리 내부에서 SOI(FF D8) ~ EOI(FF D9) 마커 직접 탐색
    soi = content.find(b"\xff\xd8")
    eoi = content.rfind(b"\xff\xd9")
    if soi != -1 and eoi != -1 and eoi > soi:
        return content[soi : eoi + 2], content[eoi + 2 :]

    return None, b""


def detect_radiometric_url(session, auth):
    """방사측정 JPEG + 온도 데이터 엔드포인트 자동 탐색."""
    for url in RADIOMETRIC_URLS:
        try:
            res = session.get(url, auth=auth, timeout=4, allow_redirects=False)
            if res.status_code == 200:
                jpeg_bytes, _ = parse_radiometric_response(res)
                if jpeg_bytes and jpeg_bytes.startswith(b"\xff\xd8"):
                    return url
            else:
                print(f"  [탐색] {url.split('/ISAPI/')[-1]} -> HTTP {res.status_code}")
        except requests.RequestException as exc:
            print(f"  [탐색 오류] {url.split('/ISAPI/')[-1]} -> {exc}")
    return None


def fetch_radiometric(session, auth, rad_url):
    res = session.get(rad_url, auth=auth, timeout=4, allow_redirects=False)
    if res.status_code != 200:
        raise RuntimeError(f"HTTP {res.status_code}")
    jpeg_bytes, append_bytes = parse_radiometric_response(res)
    if not jpeg_bytes:
        raise RuntimeError(f"JPEG 파싱 실패 (Content-Type: {res.headers.get('Content-Type')})")
    return jpeg_bytes, append_bytes


def main():
    print("QF310: 20개 구역 최고 온도 CSV + 방사측정 이미지 로거 시작")
    print(f"대상 카메라: {HOST} | 주기: {INTERVAL_SECONDS}초 | CSV: {OUTPUT}")

    auth = HTTPDigestAuth(USERNAME, PASSWORD)

    with requests.Session() as session:
        try:
            first = fetch_temperatures(session, auth)
        except RuntimeError as err:
            print("\n[연결/응답 실패] 이 카메라에서 rulesTemperatureInfo 응답을 받지 못했습니다.")
            print("상세 내용:", err)
            return

        print(f"온도 API 연결 확인 완료 ({len(first)}/20개 구역)")

        rad_url = None
        if SAVE_IMAGES:
            rad_url = detect_radiometric_url(session, auth)
            if rad_url:
                IMAGE_DIR.mkdir(parents=True, exist_ok=True)
                print(f"방사측정 이미지 API 연결 완료: {rad_url}")
                print(f"이미지 저장 폴더: {IMAGE_DIR} (매 {IMAGE_EVERY_N_SEC}초 저장)")
            else:
                print("경고: jpegPicWithAppendData 엔드포인트를 찾지 못해 온도 CSV만 저장합니다.")

        is_new = not OUTPUT.exists() or OUTPUT.stat().st_size == 0
        with OUTPUT.open("a", newline="", encoding="utf-8-sig" if is_new else "utf-8") as fp:
            writer = csv.DictWriter(fp, fieldnames=FIELDNAMES)
            if is_new:
                writer.writeheader()

            step = 0
            print("기록 중... 중지하려면 PyCharm 정지 버튼(■) 또는 Ctrl+C를 누르세요.\n")
            try:
                while True:
                    t_start = time.monotonic()
                    now = datetime.now()
                    ts = now.strftime("%Y-%m-%d %H:%M:%S")
                    file_ts = now.strftime("%Y%m%d_%H%M%S")

                    try:
                        values = fetch_temperatures(session, auth)
                        img_name = ""

                        if rad_url and (step % IMAGE_EVERY_N_SEC == 0):
                            try:
                                jpeg_bytes, append_bytes = fetch_radiometric(session, auth, rad_url)
                                img_name = f"radiometric_{file_ts}.jpg"
                                (IMAGE_DIR / img_name).write_bytes(jpeg_bytes)
                                if SAVE_RADIOMETRIC_BIN and append_bytes:
                                    (IMAGE_DIR / f"radiometric_{file_ts}.bin").write_bytes(append_bytes)
                            except RuntimeError as img_err:
                                print(f"[{ts}] 방사측정 이미지 저장 건너뜀: {img_err}")

                        row = {"timestamp": ts, "image_file": img_name}
                        row.update({f"ID{i}_max_C": values.get(i, "") for i in range(1, 21)})
                        writer.writerow(row)
                        fp.flush()

                        preview = ", ".join(f"ID{k}:{values[k]}°C" for k in sorted(values)[:4])
                        img_info = f" | IMG: {img_name}" if img_name else ""
                        print(f"[{ts}] {len(values)}/20개 저장 ({preview} ...){img_info}")
                        step += 1

                    except RuntimeError as err:
                        print(f"[{now.strftime('%H:%M:%S')}] 읽기 오류(건너뜀):", err)

                    elapsed = time.monotonic() - t_start
                    time.sleep(max(0.0, INTERVAL_SECONDS - elapsed))
            except KeyboardInterrupt:
                print("\n중지되었습니다. 저장된 CSV:", OUTPUT)


if __name__ == "__main__":
    main()