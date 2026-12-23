#!/usr/bin/env python3
"""
Apple Health 跑步数据解析脚本（仅使用 Python 3 标准库，无需安装第三方依赖）

用法：
  python3 build_data.py ~/Downloads/导出.zip
  python3 build_data.py ~/Downloads/导出.zip --trim-meters 200 --out data.json
  python3 build_data.py ~/Downloads/导出.zip --trim-meters 0   # 不裁剪轨迹首尾
"""

import argparse
import bisect
import json
import math
import os
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime


def parse_dt(s: str) -> datetime:
    return datetime.strptime(s, '%Y-%m-%d %H:%M:%S %z')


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

    # 计算每个点的累计距离
    cum = [0.0]
    for i in range(1, len(raw_pts)):
        d = haversine_m(raw_pts[i - 1][0], raw_pts[i - 1][1], raw_pts[i][0], raw_pts[i][1])
        cum.append(cum[-1] + d)

    total = cum[-1]
    if total <= trim_meters * 2.5:
        # 极短路线仅保留中间 60%
        start_cut = total * 0.2
        end_cut = total * 0.8
    else:
        start_cut = trim_meters
        end_cut = total - trim_meters

    trimmed = [pt for pt, dist in zip(raw_pts, cum) if start_cut <= dist <= end_cut]
    return trimmed if len(trimmed) >= 2 else raw_pts


def rdp(points, epsilon: float):
    """Ramer-Douglas-Peucker 轨迹抽稀算法，显著减小 JSON 体积。"""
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


def agg_by_date(recs):
    by_d = defaultdict(list)
    for r in recs:
        by_d[r['date']].append(r['val'])
    return [{'date': d, 'val': round(sum(vs) / len(vs), 2)} for d, vs in sorted(by_d.items())]


def parse_export_zip(zip_path: str, trim_meters: float = 200.0):
    if not os.path.exists(zip_path):
        raise FileNotFoundError(f'找不到文件: {zip_path}')

    with zipfile.ZipFile(zip_path, 'r') as zf:
        infos = zf.infolist()
        xml_infos = [i for i in infos if i.filename.lower().endswith('.xml')]
        if not xml_infos:
            raise ValueError('压缩包内未找到 Apple Health XML 文件')
        target_xml = max(xml_infos, key=lambda i: i.file_size)

        gpx_map = {}
        for info in infos:
            if info.filename.lower().endswith('.gpx'):
                gpx_map[os.path.basename(info.filename)] = info

        workouts = []
        vo2max_records = []
        hr_recovery_records = []
        resting_hr_records = []
        hr_raw = []

        print(f'正在流式解析 {target_xml.filename} ({target_xml.file_size / 1024 / 1024:.1f} MB)...')
        with zf.open(target_xml) as f:
            context = ET.iterparse(f, events=('end',))
            for _, elem in context:
                tag = elem.tag
                if tag == 'Workout':
                    if elem.attrib.get('workoutActivityType') == 'HKWorkoutActivityTypeRunning':
                        start_str = elem.attrib.get('startDate')
                        end_str = elem.attrib.get('endDate')
                        start_dt = parse_dt(start_str)
                        end_dt = parse_dt(end_str)
                        dur_min = float(elem.attrib.get('duration', 0))

                        stats, meta, segments = {}, {}, []
                        route_file = None
                        for child in elem:
                            if child.tag == 'WorkoutStatistics':
                                stats[child.attrib.get('type', '')] = dict(child.attrib)
                            elif child.tag == 'MetadataEntry':
                                meta[child.attrib.get('key', '')] = child.attrib.get('value', '')
                            elif child.tag == 'WorkoutEvent' and child.attrib.get('type') == 'HKWorkoutEventTypeSegment':
                                segments.append({'durMin': round(float(child.attrib.get('duration', 0)), 3)})
                            elif child.tag == 'WorkoutRoute':
                                for rchild in child:
                                    if rchild.tag == 'FileReference':
                                        route_file = os.path.basename(rchild.attrib.get('path', ''))

                        def get_stat(key, field='average'):
                            v = stats.get(key, {}).get(field)
                            return float(v) if v is not None else None

                        dist_km = get_stat('HKQuantityTypeIdentifierDistanceWalkingRunning', 'sum') or 0.0
                        steps = get_stat('HKQuantityTypeIdentifierStepCount', 'sum') or 0.0
                        kcal = get_stat('HKQuantityTypeIdentifierActiveEnergyBurned', 'sum') or 0.0
                        hr_avg = get_stat('HKQuantityTypeIdentifierHeartRate', 'average')
                        hr_max = get_stat('HKQuantityTypeIdentifierHeartRate', 'maximum')
                        hr_min = get_stat('HKQuantityTypeIdentifierHeartRate', 'minimum')
                        power_avg = get_stat('HKQuantityTypeIdentifierRunningPower', 'average')
                        stride_avg = get_stat('HKQuantityTypeIdentifierRunningStrideLength', 'average')
                        gct_avg = get_stat('HKQuantityTypeIdentifierRunningGroundContactTime', 'average')
                        vo_avg = get_stat('HKQuantityTypeIdentifierRunningVerticalOscillation', 'average')

                        elev_m = None
                        if 'HKElevationAscended' in meta:
                            parts = meta['HKElevationAscended'].split()
                            try:
                                val = float(parts[0])
                                elev_m = val / 100.0 if (len(parts) > 1 and parts[1] == 'cm') else val
                            except ValueError:
                                pass

                        temp_c = None
                        if 'HKWeatherTemperature' in meta:
                            parts = meta['HKWeatherTemperature'].split()
                            try:
                                val = float(parts[0])
                                temp_c = (val - 32.0) * 5.0 / 9.0 if (len(parts) > 1 and 'F' in parts[1]) else val
                            except ValueError:
                                pass

                        humidity = None
                        if 'HKWeatherHumidity' in meta:
                            parts = meta['HKWeatherHumidity'].split()
                            try:
                                val = float(parts[0])
                                humidity = val / 100.0 if val > 100 else val
                            except ValueError:
                                pass

                        pace = (dur_min / dist_km) if dist_km > 0.05 else None
                        cadence = (steps / dur_min) if dur_min > 0 and steps > 0 else None

                        workouts.append({
                            'startTs': int(start_dt.timestamp()),
                            'endTs': int(end_dt.timestamp()),
                            'date': start_str[:10],
                            'time': start_str[11:16],
                            'durMin': round(dur_min, 2),
                            'distKm': round(dist_km, 3),
                            'pace': round(pace, 3) if pace else None,
                            'kcal': round(kcal, 1),
                            'steps': int(round(steps)),
                            'cadence': round(cadence, 1) if cadence else None,
                            'hrAvg': round(hr_avg, 1) if hr_avg else None,
                            'hrMax': round(hr_max, 0) if hr_max else None,
                            'hrMin': round(hr_min, 0) if hr_min else None,
                            'power': round(power_avg, 1) if power_avg else None,
                            'stride': round(stride_avg, 3) if stride_avg else None,
                            'gct': round(gct_avg, 1) if gct_avg else None,
                            'vo': round(vo_avg, 2) if vo_avg else None,
                            'elevM': round(elev_m, 1) if elev_m is not None else None,
                            'tempC': round(temp_c, 1) if temp_c is not None else None,
                            'humidity': round(humidity, 0) if humidity is not None else None,
                            'indoor': meta.get('HKIndoorWorkout') == '1',
                            'source': elem.attrib.get('sourceName', ''),
                            'segments': segments,
                            'routeFile': route_file,
                        })
                    elem.clear()
                elif tag == 'Record':
                    rt = elem.attrib.get('type', '')
                    if rt == 'HKQuantityTypeIdentifierVO2Max':
                        vo2max_records.append({'date': elem.attrib.get('startDate', '')[:10], 'val': round(float(elem.attrib.get('value', 0)), 2)})
                    elif rt == 'HKQuantityTypeIdentifierHeartRateRecoveryOneMinute':
                        hr_recovery_records.append({'date': elem.attrib.get('startDate', '')[:10], 'val': round(float(elem.attrib.get('value', 0)), 1)})
                    elif rt == 'HKQuantityTypeIdentifierRestingHeartRate':
                        resting_hr_records.append({'date': elem.attrib.get('startDate', '')[:10], 'val': round(float(elem.attrib.get('value', 0)), 1)})
                    elif rt == 'HKQuantityTypeIdentifierHeartRate':
                        sd = elem.attrib.get('startDate', '')
                        try:
                            hr_raw.append((int(parse_dt(sd).timestamp()), float(elem.attrib.get('value', 0))))
                        except Exception:
                            pass
                    elem.clear()
                elif tag in ('Correlation', 'ActivitySummary', 'ClinicalRecord'):
                    elem.clear()

        workouts.sort(key=lambda w: w['startTs'])
        hr_raw.sort(key=lambda x: x[0])
        hr_ts_list = [x[0] for x in hr_raw]

        earliest_date = workouts[0]['date'][:7] + '-01' if workouts else '2025-01-01'

        for idx, w in enumerate(workouts):
            w['id'] = idx + 1
            lo = bisect.bisect_left(hr_ts_list, w['startTs'])
            hi = bisect.bisect_right(hr_ts_list, w['endTs'])
            pts = hr_raw[lo:hi]

            if pts:
                if w['hrAvg'] is None:
                    vals = [p[1] for p in pts]
                    w['hrAvg'] = round(sum(vals) / len(vals), 1)
                    w['hrMax'] = round(max(vals), 0)
                    w['hrMin'] = round(min(vals), 0)
                step = max(1, len(pts) // 80)
                sampled = pts[::step]
                if sampled[-1] != pts[-1]:
                    sampled.append(pts[-1])
                w['hrSeries'] = [[round((t - w['startTs']) / 60.0, 2), round(v, 0)] for t, v in sampled]
                zones = [0, 0, 0, 0, 0]
                for _, v in pts:
                    if v < 125: zones[0] += 1
                    elif v < 142: zones[1] += 1
                    elif v < 158: zones[2] += 1
                    elif v < 172: zones[3] += 1
                    else: zones[4] += 1
                tot_z = sum(zones) or 1
                w['hrZones'] = [round(z * 100.0 / tot_z, 1) for z in zones]
            else:
                w['hrSeries'] = []
                w['hrZones'] = []

            rf = w.get('routeFile')
            route_pts = []
            km_splits = []
            if rf and rf in gpx_map:
                with zf.open(gpx_map[rf]) as gf:
                    groot = ET.parse(gf).getroot()
                    ns = {'gpx': 'http://www.topografix.com/GPX/1/1'}
                    trkpts = groot.findall('.//gpx:trkpt', ns) or groot.findall('.//trkpt')
                    raw_pts = []
                    t0 = None
                    cum_dist = 0.0
                    last_lat, last_lon = None, None
                    last_km_idx, last_km_t = 0, 0.0
                    for pt in trkpts:
                        lat = float(pt.attrib['lat'])
                        lon = float(pt.attrib['lon'])
                        ele_el = pt.find('gpx:ele', ns)
                        if ele_el is None:
                            ele_el = pt.find('ele')
                        ele = float(ele_el.text) if ele_el is not None and ele_el.text else 0.0
                        time_el = pt.find('gpx:time', ns)
                        if time_el is None:
                            time_el = pt.find('time')
                        t_sec = 0.0
                        if time_el is not None and time_el.text:
                            dt = datetime.fromisoformat(time_el.text.replace('Z', '+00:00'))
                            if t0 is None:
                                t0 = dt
                            t_sec = (dt - t0).total_seconds()
                        spd = -1
                        for ext in pt.iter():
                            if ext.tag.endswith('speed') and ext.text:
                                try:
                                    spd = round(float(ext.text), 2)
                                except ValueError:
                                    pass
                        if last_lat is not None:
                            cum_dist += haversine_m(last_lat, last_lon, lat, lon)
                            km_now = int(cum_dist // 1000)
                            if km_now > last_km_idx:
                                dt_km = t_sec - last_km_t
                                if dt_km > 60:
                                    km_splits.append({'km': km_now, 'pace': round(dt_km / 60.0, 2)})
                                last_km_idx = km_now
                                last_km_t = t_sec
                        last_lat, last_lon = lat, lon
                        raw_pts.append([round(lat, 5), round(lon, 5), round(ele, 1), spd])

                    if raw_pts:
                        trimmed = trim_route_privacy(raw_pts, trim_meters)
                        simp = rdp(trimmed, 0.00008)
                        if len(simp) > 140:
                            simp = rdp(trimmed, 0.00015)
                        if len(simp) > 160:
                            st = max(1, len(simp) // 120)
                            simp = simp[::st] + [simp[-1]]
                        route_pts = simp

            w['route'] = route_pts
            if w['segments']:
                w['splits'] = [{'km': i + 1, 'pace': round(s['durMin'], 2)} for i, s in enumerate(w['segments']) if s['durMin'] > 0.5]
            else:
                w['splits'] = km_splits
            w.pop('segments', None)
            w.pop('routeFile', None)

    vo2_clean = [r for r in agg_by_date(vo2max_records) if r['date'] >= '2025-01-01']
    hrr_clean = [r for r in agg_by_date(hr_recovery_records) if r['date'] >= '2025-01-01']
    rhr_monthly = defaultdict(list)
    for r in agg_by_date(resting_hr_records):
        if r['date'] >= earliest_date:
            rhr_monthly[r['date'][:7]].append(r['val'])
    rhr_clean_m = [{'month': m, 'val': round(sum(vs) / len(vs), 1)} for m, vs in sorted(rhr_monthly.items())]

    return {
        'generatedAt': datetime.now().strftime('%Y-%m-%d %H:%M'),
        'privacyTrimMeters': trim_meters,
        'runs': workouts,
        'vo2max': vo2_clean,
        'hrRecovery': hrr_clean,
        'restingHRMonthly': rhr_clean_m,
    }


def main():
    parser = argparse.ArgumentParser(description='解析 Apple Health 导出包为网页所需的 data.json')
    parser.add_argument('zip_path', help='Apple Health 导出的压缩包路径（如 ~/Downloads/导出.zip）')
    parser.add_argument('--out', default='data.json', help='输出 JSON 文件路径（默认 data.json）')
    parser.add_argument('--trim-meters', type=float, default=200.0, help='首尾轨迹隐私裁剪距离，单位米（默认 200，设为 0 不裁剪）')
    args = parser.parse_args()

    result = parse_export_zip(args.zip_path, trim_meters=args.trim_meters)
    with open(args.out, 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, separators=(',', ':'))

    sz_kb = os.path.getsize(args.out) / 1024
    total_km = sum(r['distKm'] for r in result['runs'])
    print(f'完成！已生成 {args.out} ({sz_kb:.1f} KB)')
    print(f'共 {len(result["runs"])} 次跑步，累计 {total_km:.2f} km，隐私裁剪首尾各 {int(args.trim_meters)} 米。')


if __name__ == '__main__':
    main()
