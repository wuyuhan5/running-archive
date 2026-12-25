#!/usr/bin/env python3
"""
Strava 自动增量同步脚本（仅使用 Python 3 标准库，零外部依赖）

将 Strava 中最新的户外/室内跑步记录增量合并进 data.json，
自动保留历史 Apple Health 跑姿与体能数据，并对新轨迹做首尾隐私裁剪与抽稀。

必需环境变量：
  STRAVA_CLIENT_ID
  STRAVA_CLIENT_SECRET
  STRAVA_REFRESH_TOKEN

可选环境变量：
  PRIVACY_TRIM_METERS  首尾轨迹隐私裁剪距离（米，默认读取 data.json 的设置或 200）
  LOOKBACK_DAYS        每次拉取回溯天数（默认 30 天，避免漏同步）
"""

import json
import math
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone


DATA_PATH = os.environ.get('DATA_PATH', 'data.json')
LOOKBACK_DAYS = int(os.environ.get('LOOKBACK_DAYS', '30'))


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def trim_route_privacy(raw_pts, trim_meters: float):
    """裁掉轨迹起点和终点各 trim_meters 米，保护家庭/公司地址隐私。"""
    if trim_meters <= 0 or len(raw_pts) < 6:
        return raw_pts

    cum = [0.0]
    for i in range(1, len(raw_pts)):
        d = haversine_m(raw_pts[i - 1][0], raw_pts[i - 1][1], raw_pts[i][0], raw_pts[i][1])
        cum.append(cum[-1] + d)

    total = cum[-1]
    if total <= trim_meters * 2.5:
        start_cut = total * 0.2
        end_cut = total * 0.8
    else:
        start_cut = trim_meters
        end_cut = total - trim_meters

    trimmed = [pt for pt, dist in zip(raw_pts, cum) if start_cut <= dist <= end_cut]
    return trimmed if len(trimmed) >= 2 else raw_pts


def rdp(points, epsilon: float):
    """Ramer-Douglas-Peucker 轨迹抽稀算法。"""
    if len(points) < 3:
        return points
    start, end = points[0], points[-1]
    dmax = 0.0
    index = 0
    x1, y1 = start[0], start[1]
    x2, y2 = end[0], end[1]
    dx, dy = x2 - x1, y2 - y1
    denom = math.hypot(dx, dy)
    for i in range(1, len(points) - 1):
        px, py = points[i][0], points[i][1]
        d = math.hypot(px - x1, py - y1) if denom == 0 else abs(dy * px - dx * py + x2 * y1 - y2 * x1) / denom
        if d > dmax:
            index = i
            dmax = d
    if dmax > epsilon:
        res1 = rdp(points[:index + 1], epsilon)
        res2 = rdp(points[index:], epsilon)
        return res1[:-1] + res2
    return [start, end]


def http_json(url: str, method: str = 'GET', data: dict = None, headers: dict = None):
    req_headers = {'Accept': 'application/json'}
    if headers:
        req_headers.update(headers)
    body = None
    if data is not None:
        body = urllib.parse.urlencode(data).encode('utf-8')
        req_headers['Content-Type'] = 'application/x-www-form-urlencoded'
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as e:
        err_body = e.read().decode('utf-8', errors='replace')
        raise RuntimeError(f'HTTP {e.code} 请求失败 ({url}): {err_body}') from e


def refresh_access_token(client_id: str, client_secret: str, refresh_token: str) -> str:
    payload = {
        'client_id': client_id,
        'client_secret': client_secret,
        'refresh_token': refresh_token,
        'grant_type': 'refresh_token',
    }
    res = http_json('https://www.strava.com/oauth/token', method='POST', data=payload)
    token = res.get('access_token')
    if not token:
        raise RuntimeError('未能从 Strava 获取 access_token，请检查 Secrets 配置。')
    return token


def strava_get(path: str, token: str, params: dict = None):
    url = f'https://www.strava.com/api/v3{path}'
    if params:
        url += '?' + urllib.parse.urlencode(params)
    return http_json(url, headers={'Authorization': f'Bearer {token}'})


def parse_iso_ts(s: str) -> int:
    dt = datetime.fromisoformat(s.replace('Z', '+00:00'))
    return int(dt.timestamp())


def build_run_from_strava(act_summary: dict, token: str, trim_meters: float) -> dict:
    act_id = act_summary['id']
    detail = strava_get(f'/activities/{act_id}', token)

    start_utc = detail.get('start_date') or act_summary['start_date']
    start_local = detail.get('start_date_local') or act_summary['start_date_local']
    start_ts = parse_iso_ts(start_utc)

    moving_sec = float(detail.get('moving_time') or detail.get('elapsed_time') or 0)
    elapsed_sec = float(detail.get('elapsed_time') or moving_sec)
    dur_min = moving_sec / 60.0
    end_ts = start_ts + int(round(elapsed_sec))

    dist_m = float(detail.get('distance') or 0.0)
    dist_km = dist_m / 1000.0
    pace = (dur_min / dist_km) if dist_km > 0.05 else None

    # Strava 跑步步频通常返回单脚频率（如 85 rpm），转换为双脚步频（spm）
    raw_cad = detail.get('average_cadence')
    cadence = None
    if raw_cad is not None and raw_cad > 0:
        cadence = raw_cad * 2.0 if raw_cad < 130 else float(raw_cad)

    steps = int(round(cadence * dur_min)) if (cadence and dur_min > 0) else 0
    kcal = float(detail.get('calories') or 0.0)

    hr_avg = detail.get('average_heartrate')
    hr_max = detail.get('max_heartrate')
    hr_min = None
    power_avg = detail.get('average_watts')
    elev_m = detail.get('total_elevation_gain')
    indoor = bool(detail.get('trainer')) or detail.get('sport_type') == 'VirtualRun'

    # 获取轨迹与心率明细流
    hr_series = []
    hr_zones = []
    route_pts = []
    try:
        streams = strava_get(
            f'/activities/{act_id}/streams',
            token,
            params={'keys': 'time,latlng,altitude,heartrate,velocity_smooth', 'key_by_type': 'true'},
        )
    except RuntimeError:
        streams = {}

    if isinstance(streams, dict):
        time_data = (streams.get('time') or {}).get('data') or []
        hr_data = (streams.get('heartrate') or {}).get('data') or []
        latlng_data = (streams.get('latlng') or {}).get('data') or []
        alt_data = (streams.get('altitude') or {}).get('data') or []
        vel_data = (streams.get('velocity_smooth') or {}).get('data') or []

        if hr_data and time_data and len(hr_data) == len(time_data):
            valid_hr = [(t, v) for t, v in zip(time_data, hr_data) if v is not None and v > 30]
            if valid_hr:
                vals = [v for _, v in valid_hr]
                hr_min = float(min(vals))
                if hr_avg is None:
                    hr_avg = sum(vals) / len(vals)
                if hr_max is None:
                    hr_max = float(max(vals))

                step = max(1, len(valid_hr) // 80)
                sampled = valid_hr[::step]
                if sampled[-1] != valid_hr[-1]:
                    sampled.append(valid_hr[-1])
                hr_series = [[round(t / 60.0, 2), round(v, 0)] for t, v in sampled]

                zones = [0, 0, 0, 0, 0]
                for v in vals:
                    if v < 125: zones[0] += 1
                    elif v < 142: zones[1] += 1
                    elif v < 158: zones[2] += 1
                    elif v < 172: zones[3] += 1
                    else: zones[4] += 1
                tot_z = sum(zones) or 1
                hr_zones = [round(z * 100.0 / tot_z, 1) for z in zones]

        if latlng_data:
            raw_pts = []
            for idx, ll in enumerate(latlng_data):
                if not ll or len(ll) < 2:
                    continue
                ele = float(alt_data[idx]) if idx < len(alt_data) and alt_data[idx] is not None else 0.0
                spd = round(float(vel_data[idx]), 2) if idx < len(vel_data) and vel_data[idx] is not None else -1
                raw_pts.append([round(float(ll[0]), 5), round(float(ll[1]), 5), round(ele, 1), spd])
            if raw_pts:
                trimmed = trim_route_privacy(raw_pts, trim_meters)
                simp = rdp(trimmed, 0.00008)
                if len(simp) > 140:
                    simp = rdp(trimmed, 0.00015)
                if len(simp) > 160:
                    st = max(1, len(simp) // 120)
                    simp = simp[::st] + [simp[-1]]
                route_pts = simp

    # 每公里分段配速
    splits = []
    for sp in detail.get('splits_metric') or []:
        sp_dist = float(sp.get('distance') or 0)
        sp_time = float(sp.get('moving_time') or sp.get('elapsed_time') or 0)
        if sp_dist >= 300 and sp_time > 30:
            sp_pace = (sp_time / 60.0) / (sp_dist / 1000.0)
            splits.append({'km': int(sp.get('split', len(splits) + 1)), 'pace': round(sp_pace, 2)})

    # 估算步幅（m）= 总距离 / 总步数
    stride = (dist_m / steps) if (dist_m > 0 and steps > 0) else None

    return {
        'stravaId': act_id,
        'startTs': start_ts,
        'endTs': end_ts,
        'date': start_local[:10],
        'time': start_local[11:16],
        'durMin': round(dur_min, 2),
        'distKm': round(dist_km, 3),
        'pace': round(pace, 3) if pace else None,
        'kcal': round(kcal, 1),
        'steps': steps,
        'cadence': round(cadence, 1) if cadence else None,
        'hrAvg': round(float(hr_avg), 1) if hr_avg is not None else None,
        'hrMax': round(float(hr_max), 0) if hr_max is not None else None,
        'hrMin': round(float(hr_min), 0) if hr_min is not None else None,
        'power': round(float(power_avg), 1) if power_avg is not None else None,
        'stride': round(stride, 3) if stride else None,
        'gct': None,
        'vo': None,
        'elevM': round(float(elev_m), 1) if elev_m is not None else None,
        'tempC': None,
        'humidity': None,
        'indoor': indoor,
        'source': detail.get('device_name') or 'Strava',
        'hrSeries': hr_series,
        'hrZones': hr_zones,
        'route': route_pts,
        'splits': splits,
    }


def main():
    client_id = os.environ.get('STRAVA_CLIENT_ID', '').strip()
    client_secret = os.environ.get('STRAVA_CLIENT_SECRET', '').strip()
    refresh_token = os.environ.get('STRAVA_REFRESH_TOKEN', '').strip()

    if not (client_id and client_secret and refresh_token):
        print('跳过同步：未配置 STRAVA_CLIENT_ID / STRAVA_CLIENT_SECRET / STRAVA_REFRESH_TOKEN。')
        sys.exit(1)

    if not os.path.exists(DATA_PATH):
        print(f'找不到 {DATA_PATH}，无法执行增量合并。')
        sys.exit(1)

    with open(DATA_PATH, 'r', encoding='utf-8') as f:
        data = json.load(f)

    runs = data.get('runs', [])
    trim_meters = float(os.environ.get('PRIVACY_TRIM_METERS', data.get('privacyTrimMeters', 200.0)))

    existing_strava_ids = {r.get('stravaId') for r in runs if r.get('stravaId')}
    existing_start_ts = [r['startTs'] for r in runs if r.get('startTs')]
    max_id = max((r.get('id', 0) for r in runs), default=0)

    latest_ts = max(existing_start_ts) if existing_start_ts else 0
    after_ts = max(0, latest_ts - LOOKBACK_DAYS * 86400) if latest_ts else 0

    print('正在刷新 Strava Access Token...')
    token = refresh_access_token(client_id, client_secret, refresh_token)

    print(f'正在拉取 Strava 跑步活动（after={after_ts}）...')
    params = {'per_page': 50, 'page': 1}
    if after_ts > 0:
        params['after'] = after_ts
    activities = strava_get('/athlete/activities', token, params=params)

    run_types = {'Run', 'TrailRun', 'VirtualRun'}
    added = 0

    for act in activities:
        if act.get('type') not in run_types and act.get('sport_type') not in run_types:
            continue
        act_id = act.get('id')
        if act_id in existing_strava_ids:
            continue
        act_ts = parse_iso_ts(act['start_date'])
        # 5 分钟容差去重，避免与 Apple Health 历史导入重复
        if any(abs(t - act_ts) <= 300 for t in existing_start_ts):
            continue

        print(f'发现新跑步：{act.get("start_date_local", "")[:16]} · {act.get("distance", 0)/1000:.2f} km (Strava #{act_id})')
        new_run = build_run_from_strava(act, token, trim_meters)
        max_id += 1
        new_run['id'] = max_id
        runs.append(new_run)
        existing_strava_ids.add(act_id)
        existing_start_ts.append(act_ts)
        added += 1

    if added == 0:
        print('没有发现新的 Strava 跑步记录，data.json 保持不变。')
        return

    runs.sort(key=lambda r: r['startTs'])
    data['runs'] = runs
    now_str = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    data['generatedAt'] = now_str
    data['lastStravaSync'] = now_str

    with open(DATA_PATH, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, separators=(',', ':'))

    print(f'同步完成！新增 {added} 次跑步，当前累计 {len(runs)} 次。')


if __name__ == '__main__':
    main()
