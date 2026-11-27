"""Isolated visible-mark worker. No metadata stripping or cloud calls."""
import sys,json
from pathlib import Path
root=Path(__import__('os').environ.get('VISIBLE_MARKS_HOME') or Path(__file__).resolve().parents[1]/'runtime/visible-ai-marks')
sys.path.insert(0,str(root))
from adapter import clean_visible
if __name__=='__main__':
 try:print(json.dumps(clean_visible(sys.argv[1],sys.argv[2]),ensure_ascii=True))
 except Exception as exc:print(json.dumps({'error':str(exc)},ensure_ascii=True));sys.exit(1)