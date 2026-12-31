"""Generate the self-contained offline workbench preview from the repository."""
from base64 import b64encode
from pathlib import Path
import sys

APP = Path(__file__).resolve().parents[1] / 'AutoReview'


def standalone():
    page = (APP / 'studio.html').read_text(encoding='utf-8')
    for tag, value in {
        'MODE': 'preview',
        'IMAGE': b64encode((APP / 'stick.webp').read_bytes()).decode('ascii'),
        'REPORTDEMO': b64encode((APP / 'demo.html').read_bytes()).decode('ascii'),
    }.items():
        token = '/*' + tag + '*/'
        if page.count(token) != 1:
            raise ValueError('unexpected template marker ' + tag)
        page = page.replace(token, value)
    return page


if __name__ == '__main__':
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else APP.parent / 'dist/ReFrame-Preview.html'
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open('x', encoding='utf-8', newline='\n') as stream:
        stream.write(standalone())
    print(out)
