"""Explicit photo-sRGB -> limited-range BT.601 YUV, preserving sRGB transfer."""
import re
import subprocess
import imageio_ffmpeg
from .task_control import checkpoint

FILTER=('scale=in_range=pc:out_range=tv:out_color_matrix=bt601:flags=accurate_rnd+full_chroma_int'
        ',setparams=range=limited:color_primaries=bt709:color_trc=iec61966-2-1:colorspace=smpte170m')
CONTRACT={'source':'8-bit full-range sRGB RGB; source profiles resolved by working decoder',
    'primaries':'bt709','transfer':'iec61966-2-1','matrix':'smpte170m','range':'tv','pixel_format':'yuv420p',
    'conversion':'explicit libswscale RGB to BT.601 YUV, retaining legacy matrix and source sRGB primaries/transfer; no BT.709 OETF/BT.1886 reinterpretation',
    'limitations':'8-bit lossy H.264 with 4:2:0 chroma; metadata-aware playback required, not HDR or calibrated broadcast grading'}


def output_parameters():
    return ['-vf',FILTER,'-color_primaries','bt709','-color_trc','iec61966-2-1',
        '-colorspace','smpte170m','-color_range','tv','-chroma_sample_location','left','-movflags','+faststart']


def inspect_first_frame(path):
    checkpoint('核对视频色彩矩阵、范围与传递标记')
    result=subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-hide_banner','-i',str(path),
        '-map','0:v:0','-frames:v','1','-vf','showinfo','-f','null','-'],
        capture_output=True,text=True,encoding='utf-8',errors='replace',timeout=30)
    match=re.search(r'color_range:(\S+) color_space:(\S+) color_primaries:(\S+) color_trc:(\S+)',result.stderr)
    if result.returncode or not match:raise ValueError('视频首帧或色彩标记读取失败，未发布输出')
    actual=dict(zip(['range','matrix','primaries','transfer'],match.groups()))
    if any(actual[key]!=CONTRACT[key] for key in actual):raise ValueError('视频实际色彩标记与所选转换不一致，未发布输出')
    return actual
