"""剪辑真实窗口录像，添加数据来源与计算分工字幕。"""
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / 'docs/evidence/video-demo'
FFMPEG = ROOT / '.venv/recording-tools/imageio_ffmpeg/binaries/ffmpeg-win-x86_64-v7.1.exe'
DESKTOP = Path('C:/Users/Anduril/Desktop')


def timestamp(seconds):
    return f'{int(seconds)//3600}:{int(seconds)//60%60:02}:{seconds%60:05.2f}'


def render(kind, filename, scenes):
    header = '''[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1320
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Microsoft YaHei,30,&H00FFFFFF,&H00FFFFFF,&H00171717,&H00171717,0,0,0,0,100,100,0,0,1,1,0,2,30,30,22,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    filters, streams, elapsed, events = [], [], 0, []
    for index, (source, start, end, caption) in enumerate(scenes):
        filters.append(f'[{source}:v]trim=start={start}:end={end},setpts=PTS-STARTPTS[v{index}]')
        streams.append(f'[v{index}]')
        duration = end-start
        text = caption + r'\N合成数据：五种像差、照明渐变与噪声 | 真实窗口操作，已剪去部分等待'
        events.append(f'Dialogue: 0,{timestamp(elapsed)},{timestamp(elapsed+duration)},Default,,0,0,0,,{text}\n')
        elapsed += duration
    subtitle = EVIDENCE / f'{kind}.ass'
    subtitle.write_text(header+''.join(events), encoding='utf-8-sig')
    filters.append(''.join(streams)+f'concat=n={len(scenes)}:v=1:a=0,scale=1920:1200,pad=1920:1320:0:0:color=0x171717,subtitles={kind}.ass[out]')
    output = DESKTOP / filename
    command = [str(FFMPEG), '-hide_banner', '-loglevel', 'error', '-y',
               '-i', 'traditional-recording.mp4', '-i', 'kimi-recording.mp4',
               '-filter_complex', ';'.join(filters), '-map', '[out]',
               '-c:v', 'libx264', '-preset', 'fast', '-crf', '18', '-threads', '4',
               '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(output)]
    subprocess.run(command, cwd=EVIDENCE, check=True)
    return {'path': str(output), 'duration_s': elapsed, 'scenes': scenes}


if __name__ == '__main__':
    first = render('traditional', 'AxiRayLab_01_传统算法_单张干涉图.mp4', [
        (0, 85, 130, '01 传统数值计算 | 导入单张载频条纹图，执行傅里叶解调与波前重建'),
        (0, 164, 194, '计算过程 | 频谱 → 侧带提取 → 解包相位'),
        (0, 205, 218, '计算结果 | PV 275.635 nm，RMS 58.462 nm；查看低阶拟合残差'),
        (0, 231, 250.5, '输出建议与保存 | 优先检查离焦、对准与参考波设置'),
    ])
    second = render('kimi', 'AxiRayLab_02_KimiK3在线分析_单张干涉图.mp4', [
        (1, 0, 28, '02 在线辅助分析 | 已配置 kimi-k3，统一管理传统算法、本地模型与在线 API'),
        (0, 85, 104, '输入准备片段 | 两段演示使用同一张合成条纹图与相同参数'),
        (1, 60, 96, '真实计算与调用 | 傅里叶算法生成指标，点击分析按钮发送指标摘要'),
        (1, 138, 162, 'Kimi-k3 实际 API 回复 | 判断离焦为主，给出复核与调整方向'),
    ])
    (EVIDENCE/'videos.json').write_text(json.dumps([first, second], ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps([first, second], ensure_ascii=False))
