"""Keep generated page markup, source media and source links in a separate surface."""
import re
from html import escape
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Comment

TAGS = set('main article section header footer aside div span p h1 h2 h3 h4 h5 h6 a img pre code blockquote ul ol li table thead tbody tfoot tr th td strong em b i u s del br hr figure figcaption sup sub details summary dl dt dd mark abbr time style'.split())
DROP = 'script,iframe,object,embed,form,input,button,textarea,select,link,meta,base,svg,math,template'


def css(value: str) -> str:
    value = re.sub(r'@import\s+[^;]+;?', '', value, flags=re.I)
    value = re.sub(r'url\s*\([^)]*\)', 'none', value, flags=re.I)
    if re.search(r'expression\s*\(|javascript:|behavior\s*:|-moz-binding', value, re.I):
        return ''
    return value


def sanitize(raw: str, source: dict) -> str:
    soup = BeautifulSoup(raw, 'html.parser')
    links = set(source.get('source_links', []))
    images = {item['url'] for item in source.get('source_images', [])}
    for node in list(soup.select(DROP)):
        node.decompose()
    for node in list(soup.find_all(True)):
        if node.name is None:
            continue
        if node.name not in TAGS:
            node.unwrap(); continue
        allowed = {'class', 'style', 'title', 'aria-label'}
        allowed |= {'href'} if node.name == 'a' else {'src', 'alt', 'width', 'height'} if node.name == 'img' else {'colspan', 'rowspan'} if node.name in {'td', 'th'} else set()
        node.attrs = {key: value for key, value in node.attrs.items() if key in allowed}
        if node.name == 'style':
            node.string = css(node.get_text())
        if node.get('style'):
            node['style'] = css(str(node['style']))
        if node.name == 'a':
            url = urljoin(source.get('url') or '', str(node.get('href') or ''))
            if url not in links or urlsplit(url).scheme not in {'http', 'https'}:
                node.attrs.pop('href', None)
            else:
                node['href'] = url
                node['target'] = '_blank'; node['rel'] = 'noopener noreferrer'
        if node.name == 'img':
            url = urljoin(source.get('url') or '', str(node.get('src') or ''))
            prefix = (source.get('url') or '').rstrip('/') + '/'
            if url not in images and url.startswith(prefix):
                asset = url[len(prefix):]
                matches = [candidate for candidate in images if urlsplit(candidate).path.endswith('/' + asset)]
                if len(matches) == 1:
                    url = matches[0]
            if url not in images or urlsplit(url).scheme not in {'http', 'https'}:
                node.decompose(); continue
            node['src'] = url
            node['loading'] = 'lazy'; node['referrerpolicy'] = 'no-referrer'
            node['alt'] = str(node.get('alt') or next((x.get('alt', '') for x in source['source_images'] if x['url'] == url), '来源配图'))
    # A complete HTML document is accepted, but the iframe owns its document shell.
    return str(soup).strip()


def fallback(page, source: dict) -> str:
    out = [f'<p class="lead">{escape(page.lead)}</p>']
    if page.facts:
        out.append('<dl class="facts">' + ''.join(f'<div><dt>{escape(f.label)}</dt><dd>{escape(f.value)}</dd></div>' for f in page.facts) + '</dl>')
    pictures = source.get('source_images', [])[:3]
    for index, section in enumerate(page.sections):
        out.append(f'<section><h2>{escape(section.heading)}</h2>')
        out.extend(f'<p>{escape(p)}</p>' for p in section.paragraphs)
        if section.bullets:
            out.append('<ul>' + ''.join(f'<li>{escape(p)}</li>' for p in section.bullets) + '</ul>')
        if index < len(pictures):
            image = pictures[index]
            out.append(f'<figure><img src="{escape(image["url"], quote=True)}" alt="{escape(image.get("alt", "来源配图"), quote=True)}"><figcaption>{escape(image.get("alt", "来源配图"))}</figcaption></figure>')
        out.append('</section>')
    return sanitize(''.join(out), source)


def text_sections(html: str) -> list[dict]:
    """Derive the existing text view from the same HTML body, without a second AI rewrite."""
    soup = BeautifulSoup(html, 'html.parser')
    for style in soup.select('style'):
        style.decompose()
    sections = []
    current = {'heading': '正文', 'paragraphs': [], 'bullets': []}
    for node in soup.find_all(['h1', 'h2', 'h3', 'h4', 'p', 'pre', 'li', 'tr', 'figcaption', 'blockquote']):
        if node.find_parent(['pre', 'li', 'tr', 'blockquote']):
            continue
        value = node.get_text('', strip=False).strip('\n') if node.name == 'pre' else node.get_text(' ', strip=True)
        if not value:
            continue
        if node.name in {'h1', 'h2'}:
            if current['paragraphs'] or current['bullets']:
                if len(sections) < 15:
                    sections.append(current)
                    current = {'heading': value[:180], 'paragraphs': [], 'bullets': []}
                else:
                    if len(current['paragraphs']) < 20:
                        current['paragraphs'].append(value)
                    else:
                        current['paragraphs'][-1] += '\n\n' + value
            else:
                current['heading'] = value[:180]
            continue
        if node.name == 'tr':
            value = ' | '.join(cell.get_text(' ', strip=True) for cell in node.find_all(['td', 'th'], recursive=False))
        target = current['bullets'] if node.name == 'li' else current['paragraphs']
        limit = 30 if node.name == 'li' else 20
        if len(target) < limit:
            target.append(value)
        else:
            target[-1] += '\n\n' + value
    if current['paragraphs'] or current['bullets']:
        sections.append(current)
    other = [str(node).strip() for node in soup.find_all(string=True)
             if not isinstance(node, Comment) and str(node).strip() and not node.find_parent(['h1','h2','h3','h4','p','pre','li','tr','figcaption','blockquote'])]
    if other:
        text = '\n'.join(other)
        if len(sections) < 16:
            sections.append({'heading': '补充信息' if sections else '正文', 'paragraphs': [text], 'bullets': []})
        elif sections[-1]['paragraphs']:
            sections[-1]['paragraphs'][-1] += '\n\n' + text
        else:
            sections[-1]['paragraphs'] = [text]
    return sections
