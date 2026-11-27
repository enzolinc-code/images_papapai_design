"""GET-only recovery. This executable cannot send an image-generation request."""
import argparse,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import image_transfer,task_recovery

def main():
    p=argparse.ArgumentParser();p.add_argument('folder');p.add_argument('--timeout',type=int,default=900);a=p.parse_args()
    folder=Path(a.folder)
    if image_transfer.valid(folder/'raw.png'):return
    if not task_recovery.receipt_ready(folder):raise ValueError('缺少可信原回执，只续下载入口不会提交生图')
    image_transfer.response_image(folder/'channel3-response.json',folder/'raw.png',folder/'channel3-transfer.json',a.timeout,2)
    print('原回执下载完成，未发送生图请求')

if __name__=='__main__':main()
