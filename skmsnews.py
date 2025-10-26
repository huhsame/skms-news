import streamlit as st
import requests
import gspread
from google.auth import default
from google import genai
import pandas as pd
import os
from datetime import datetime, timedelta
import json
from dotenv import load_dotenv
import time
import warnings

# Pydantic 경고 메시지 숨기기
warnings.filterwarnings("ignore", category=UserWarning, module="pydantic")

# 환경변수 로드
load_dotenv()

# 페이지 설정
st.set_page_config(
    page_title="SKMS 뉴스레터",
    page_icon="📰",
    layout="wide",
    initial_sidebar_state="expanded"
)

# 환경변수
NAVER_CLIENT_ID = os.getenv('NAVER_CLIENT_ID')
NAVER_CLIENT_SECRET = os.getenv('NAVER_CLIENT_SECRET')
GEMINI_API_KEY = os.getenv('GEMINI_API_KEY')
ADMIN_PASSWORD = os.getenv('ADMIN_PASSWORD')
GOOGLE_SHEET_URL = os.getenv('GOOGLE_SHEET_URL')
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv('GOOGLE_SERVICE_ACCOUNT_FILE')

# Gemini API 설정
if GEMINI_API_KEY:
    client = genai.Client(api_key=GEMINI_API_KEY)
else:
    client = None

# 구글 시트 연결 함수
@st.cache_resource
def connect_google_sheets():
    """구글 시트에 연결"""
    try:
        # 서비스 계정 파일 확인
        if not GOOGLE_SERVICE_ACCOUNT_FILE or not os.path.exists(GOOGLE_SERVICE_ACCOUNT_FILE):
            st.error(f"❌ 서비스 계정 파일을 찾을 수 없습니다: {GOOGLE_SERVICE_ACCOUNT_FILE}")
            return None
        
        # 구글 시트 URL 확인
        if not GOOGLE_SHEET_URL:
            st.error("❌ 구글 시트 URL이 설정되지 않았습니다.")
            return None
        
        # gspread 클라이언트 생성
        gc = gspread.service_account(filename=GOOGLE_SERVICE_ACCOUNT_FILE)
        
        # 구글 시트 열기
        spreadsheet = gc.open_by_url(GOOGLE_SHEET_URL)
        
        # 연결 테스트
        try:
            spreadsheet.title  # 시트 제목 읽기 테스트
            st.success("✅ 구글 시트 연결 성공!")
        except Exception as test_error:
            st.error(f"❌ 구글 시트 접근 권한이 없습니다: {str(test_error)}")
            st.info("💡 구글 시트에 서비스 계정 이메일을 공유해주세요: keyring@gpters-2c5a2.iam.gserviceaccount.com")
            return None
            
        return spreadsheet
    except Exception as e:
        st.error(f"❌ 구글 시트 연결 실패: {str(e)}")
        st.info("💡 환경변수와 서비스 계정 파일을 확인해주세요.")
        return None

def get_or_create_worksheet(spreadsheet, worksheet_name, headers):
    """워크시트 가져오기 또는 생성"""
    try:
        worksheet = spreadsheet.worksheet(worksheet_name)
    except gspread.WorksheetNotFound:
        worksheet = spreadsheet.add_worksheet(title=worksheet_name, rows=1000, cols=len(headers))
        worksheet.append_row(headers)
    return worksheet

# 네이버 뉴스 API 함수 (개선된 버전)
def fetch_naver_news(query="SK", display=50, start=1, sort="date"):
    """네이버 뉴스 API로 뉴스 검색 - SK가 제목에 포함된 뉴스만"""
    url = "https://openapi.naver.com/v1/search/news.json"
    headers = {
        'X-Naver-Client-Id': NAVER_CLIENT_ID,
        'X-Naver-Client-Secret': NAVER_CLIENT_SECRET
    }
    # 제목에 SK가 포함된 뉴스만 검색
    params = {
        'query': f'"{query}"',  # 정확한 매칭을 위해 따옴표 추가
        'display': display,
        'start': start,
        'sort': sort
    }
    
    try:
        response = requests.get(url, headers=headers, params=params, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        # 제목에 SK가 포함된 뉴스만 필터링
        if 'items' in data:
            filtered_items = []
            for item in data['items']:
                title = item.get('title', '').replace('<b>', '').replace('</b>', '')
                if 'SK' in title.upper():
                    filtered_items.append(item)
            data['items'] = filtered_items
        
        return data
    except requests.exceptions.RequestException as e:
        st.error(f"네이버 뉴스 API 호출 실패: {str(e)}")
        return None

def filter_news_by_date(news_data, days=7):
    """최근 N일간의 뉴스만 필터링"""
    if not news_data or 'items' not in news_data:
        return []
    
    cutoff_date = datetime.now() - timedelta(days=days)
    filtered_news = []
    
    for item in news_data['items']:
        try:
            # 네이버 뉴스 날짜 형식: "Wed, 01 Jan 2025 00:00:00 +0900"
            pub_date = datetime.strptime(item['pubDate'], "%a, %d %b %Y %H:%M:%S %z")
            if pub_date.replace(tzinfo=None) >= cutoff_date:
                filtered_news.append(item)
        except ValueError:
            # 날짜 파싱 실패 시 포함하지 않음
            continue
    
    return filtered_news

# SK 키워드 필터링 (제목에 SK가 포함된 기사만)
def filter_sk_news(news_list):
    """제목에 SK가 포함된 뉴스만 필터링"""
    if not news_list:
        return []
    
    sk_news = []
    for news in news_list:
        title = news.get('title', '').replace('<b>', '').replace('</b>', '').upper()
        if 'SK' in title:
            sk_news.append(news)
    
    return sk_news

# 기사에서 이미지 추출 (개선된 버전)
def extract_article_image(url):
    """기사 URL에서 대표 이미지 추출 - 개선된 버전"""
    try:
        import requests
        from bs4 import BeautifulSoup
        
        response = requests.get(url, timeout=15, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
            'Accept-Language': 'ko-KR,ko;q=0.9,en;q=0.8',
            'Accept-Encoding': 'gzip, deflate, br',
            'Connection': 'keep-alive',
            'Upgrade-Insecure-Requests': '1'
        })
        response.raise_for_status()
        
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # 우선순위별 이미지 선택자
        image_selectors = [
            # Open Graph 및 Twitter Card 메타 태그 (최우선)
            'meta[property="og:image"]',
            'meta[name="twitter:image"]',
            'meta[name="twitter:image:src"]',
            
            # 뉴스 사이트별 특화 선택자
            'img.article-image',
            'img.news-image',
            'img.main-image',
            'img.thumb-image',
            'img[class*="article"]',
            'img[class*="news"]',
            'img[class*="main"]',
            'img[class*="thumb"]',
            'img[class*="headline"]',
            'img[class*="featured"]',
            
            # 일반적인 이미지 선택자
            'article img',
            '.content img',
            '.post img',
            '.entry img',
            'main img',
            
            # 첫 번째 이미지 (최후 수단)
            'img'
        ]
        
        for selector in image_selectors:
            img_tags = soup.select(selector)
            for img_tag in img_tags:
                if img_tag.name == 'meta':
                    image_url = img_tag.get('content')
                else:
                    image_url = img_tag.get('src') or img_tag.get('data-src') or img_tag.get('data-lazy')
                
                if image_url and is_valid_image_url(image_url):
                    # 상대 URL을 절대 URL로 변환
                    if image_url.startswith('//'):
                        image_url = 'https:' + image_url
                    elif image_url.startswith('/'):
                        from urllib.parse import urljoin
                        image_url = urljoin(url, image_url)
                    elif not image_url.startswith('http'):
                        from urllib.parse import urljoin
                        image_url = urljoin(url, image_url)
                    
                    # 이미지 크기 확인 (너무 작은 이미지는 제외)
                    if check_image_size(image_url):
                        return image_url
        
        return None
    except Exception as e:
        print(f"이미지 추출 실패: {str(e)}")
        return None

def is_valid_image_url(url):
    """유효한 이미지 URL인지 확인"""
    if not url:
        return False
    
    # 일반적인 이미지 확장자
    image_extensions = ['.jpg', '.jpeg', '.png', '.gif', '.webp', '.bmp', '.svg']
    url_lower = url.lower()
    
    # 확장자 확인
    for ext in image_extensions:
        if ext in url_lower:
            return True
    
    # URL에 이미지 관련 키워드가 있는지 확인
    image_keywords = ['image', 'img', 'photo', 'picture', 'thumb', 'thumbnail']
    for keyword in image_keywords:
        if keyword in url_lower:
            return True
    
    return True  # 기본적으로 허용

def check_image_size(url):
    """이미지 크기 확인 (너무 작은 이미지는 제외)"""
    try:
        import requests
        from PIL import Image
        from io import BytesIO
        
        response = requests.head(url, timeout=5)
        if response.status_code == 200:
            content_length = response.headers.get('content-length')
            if content_length and int(content_length) < 1000:  # 1KB 미만은 제외
                return False
        
        # 실제 이미지 크기 확인
        response = requests.get(url, timeout=10)
        if response.status_code == 200:
            img = Image.open(BytesIO(response.content))
            width, height = img.size
            # 최소 100x100 픽셀 이상
            return width >= 100 and height >= 100
        
        return True
    except:
        return True  # 확인 실패 시 허용

# Firecrawl MCP를 이용한 기사 크롤링
def crawl_article_with_firecrawl(url):
    """Firecrawl MCP를 이용해 기사 본문 크롤링"""
    try:
        # 실제 Firecrawl MCP 호출
        # 이 함수는 MCP 클라이언트를 통해 호출됩니다
        # 현재는 임시로 requests 사용
        response = requests.get(url, timeout=30)
        response.raise_for_status()
        
        # BeautifulSoup을 사용한 HTML 파싱
        from bs4 import BeautifulSoup
        soup = BeautifulSoup(response.content, 'html.parser')
        
        # 기사 본문 추출 (일반적인 뉴스 사이트 구조)
        article_content = ""
        
        # 다양한 뉴스 사이트의 본문 선택자 시도
        selectors = [
            'div.article-body',
            'div.article-content', 
            'div.news-content',
            'div.content',
            'article',
            'div.article'
        ]
        
        for selector in selectors:
            article = soup.select_one(selector)
            if article:
                # 텍스트만 추출하고 정리
                article_content = article.get_text(strip=True)
                break
        
        if not article_content:
            # 선택자가 없으면 전체 body에서 텍스트 추출
            body = soup.find('body')
            if body:
                article_content = body.get_text(strip=True)
        
        return article_content[:2000] if article_content else f"기사 본문을 추출할 수 없습니다. (URL: {url})"
    except Exception as e:
        st.error(f"기사 크롤링 실패: {str(e)}")
        return None

# Gemini를 이용한 게시글 생성 (SKMS PDF 직접 활용)
def generate_blog_post_with_gemini(news_title, news_content, skms_content):
    """Gemini를 이용해 SKMS와 뉴스를 결합한 게시글 생성"""
    if not client:
        return "Gemini API가 설정되지 않았습니다."
    
    try:
        # SKMS PDF 파일이 있으면 직접 활용
        if os.path.exists('SKMS.pdf'):
            with open('SKMS.pdf', 'rb') as pdf_file:
                pdf_data = pdf_file.read()
            
            from google.genai import types
            
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=[
                    types.Part.from_bytes(
                        data=pdf_data,
                        mime_type='application/pdf',
                    ),
                    f"""
다음 뉴스 기사를 SKMS 기업정신 문서와 연결하여 직원들과 공유할 만한 블로그 게시글을 작성해주세요.

뉴스 제목: {news_title}
뉴스 내용: {news_content}

위의 SKMS 문서를 참고하여 다음 형식으로 작성해주세요:
1. 흥미로운 제목
2. 뉴스 요약
3. SKMS 가치와의 연결점 (문서의 차트, 다이어그램, 표 등 시각적 요소도 활용)
4. 직원들에게 전하는 메시지
5. SKMS 문서의 관련 섹션 인용
"""
                ]
            )
            return response.text
        else:
            # PDF가 없으면 기존 방식 사용
            prompt = f"""
다음 뉴스 기사를 SKMS 기업정신과 연결하여 직원들과 공유할 만한 블로그 게시글을 작성해주세요.

뉴스 제목: {news_title}
뉴스 내용: {news_content}

SKMS 내용: {skms_content}

다음 형식으로 작성해주세요:
1. 흥미로운 제목
2. 뉴스 요약
3. SKMS 가치와의 연결점
4. 직원들에게 전하는 메시지
"""
            
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt
            )
            return response.text
    except Exception as e:
        st.error(f"게시글 생성 실패: {str(e)}")
        return None

# SKMS 문서 읽기 (인라인 PDF 데이터 전달 방식)
@st.cache_data
def read_skms_document():
    """SKMS.pdf 문서 읽기 - 인라인 PDF 데이터 전달 방식"""
    try:
        if os.path.exists('SKMS.pdf') and client:
            try:
                # PDF 파일을 바이트로 읽기
                with open('SKMS.pdf', 'rb') as pdf_file:
                    pdf_data = pdf_file.read()
                
                # Gemini로 PDF 내용 직접 처리
                from google.genai import types
                
                response = client.models.generate_content(
                    model="gemini-2.5-flash",
                    contents=[
                        types.Part.from_bytes(
                            data=pdf_data,
                            mime_type='application/pdf',
                        ),
                        "이 SKMS 기업정신 문서의 핵심 내용을 요약해주세요. "
                        "직원들과 공유할 때 참고할 수 있도록 주요 가치와 원칙을 정리해주세요. "
                        "문서의 시각적 요소(차트, 다이어그램, 표 등)도 함께 분석해주세요."
                    ]
                )
                return response.text
            except Exception as e:
                st.warning(f"Gemini PDF 처리 실패, 기본 내용 사용: {str(e)}")
                return "SKMS 기업정신 문서 (PDF 처리 실패로 기본 내용 사용)"
        else:
            return "SKMS 기업정신 문서를 찾을 수 없습니다."
    except Exception as e:
        st.error(f"SKMS 문서 읽기 실패: {str(e)}")
        return ""

# Streamlit UI
def main():
    st.title("📰 SKMS 뉴스레터")
    
    # 사이드바 네비게이션
    page = st.sidebar.selectbox("페이지 선택", ["일반 뷰", "관리자 뷰"])
    
    if page == "일반 뷰":
        show_public_view()
    elif page == "관리자 뷰":
        show_admin_view()

def show_public_view():
    """일반 직원용 뷰"""
    # 메인 타이틀과 설명
    st.markdown("""
    <div style="text-align: center; padding: 2rem 0; background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); 
                border-radius: 15px; margin-bottom: 2rem; color: white;">
        <h1 style="margin: 0; font-size: 2.5rem;">📰 SKMS 뉴스레터</h1>
        <p style="margin: 0.5rem 0 0 0; font-size: 1.2rem; opacity: 0.9;">SK 관련 최신 뉴스와 기업정신을 연결한 인사이트</p>
    </div>
    """, unsafe_allow_html=True)
    
    st.header("📖 발행된 게시글")
    
    # 구글 시트에서 발행된 게시글 가져오기
    spreadsheet = connect_google_sheets()
    if not spreadsheet:
        st.error("구글 시트에 연결할 수 없습니다.")
        return
    
    try:
        blog_posts_worksheet = get_or_create_worksheet(
            spreadsheet, 
            "blog_posts", 
            ["post_id", "created_at", "news_title", "news_link", "full_content", "skms_content", "final_post"]
        )
        
        # 발행된 게시글 데이터 가져오기
        records = blog_posts_worksheet.get_all_records()
        
        # 최신순으로 정렬 (created_at 기준 내림차순)
        if records:
            def sort_by_date(record):
                created_at = record.get('created_at', '2020-01-01 00:00:00')
                try:
                    return datetime.strptime(created_at, '%Y-%m-%d %H:%M:%S')
                except:
                    return datetime(2020, 1, 1)
            
            records = sorted(records, key=sort_by_date, reverse=True)
        
        if not records:
            st.markdown("""
            <div style="text-align: center; padding: 3rem; background-color: #f8f9fa; 
                        border-radius: 15px; border: 2px dashed #dee2e6;">
                <h3 style="color: #6c757d; margin-bottom: 1rem;">📝 게시글이 없습니다</h3>
                <p style="color: #6c757d; margin: 0;">아직 발행된 게시글이 없습니다.</p>
            </div>
            """, unsafe_allow_html=True)
            return
        
        # 자세히 보기 모드가 활성화된 게시글이 있는지 확인
        active_view = None
        for record in records:
            post_id = record.get('post_id', '')
            if st.session_state.get(f"view_post_{post_id}", False):
                active_view = record
                break
        
        # 자세히 보기 모드가 활성화되어 있으면 해당 게시글만 전체 화면으로 표시
        if active_view:
            display_blog_post_card(active_view)
        else:
            # 게시글 목록을 그리드 형식으로 표시
            for i in range(0, len(records), 2):
                cols = st.columns(2)
                for j, col in enumerate(cols):
                    if i + j < len(records):
                        record = records[i + j]
                        with col:
                            display_blog_post_card(record)
            
    except Exception as e:
        st.error(f"게시글 로드 실패: {str(e)}")

def display_news_card(news, index):
    """뉴스 카드 표시"""
    with st.container(border=True, height=400):
        # 카드 헤더
        title = news.get('title', '').replace('<b>', '').replace('</b>', '')
        st.markdown(f"### 📰 {title[:60]}{'...' if len(title) > 60 else ''}")
        
        # 날짜와 링크
        col1, col2 = st.columns([2, 1])
        with col1:
            pub_date = news.get('pubDate', '')
            if pub_date:
                try:
                    date_obj = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %z")
                    formatted_date = date_obj.strftime("%m/%d %H:%M")
                    st.caption(f"📅 {formatted_date}")
                except:
                    st.caption(f"📅 {pub_date}")
        
        with col2:
            st.link_button("🔗 기사 보기", news.get('link', '#'))
        
        # 설명
        description = news.get('description', '')
        if description:
            st.write(f"📝 {description[:100]}{'...' if len(description) > 100 else ''}")
        
        # 이미지 썸네일
        image_url = extract_article_image(news.get('link', ''))
        if image_url:
            try:
                st.image(image_url, caption="기사 이미지", use_column_width=True)
            except:
                st.markdown("🖼️ 이미지 로드 실패")
        else:
            st.markdown("🖼️ 이미지 없음")

def display_news_card_with_selection(news, index):
    """선택 기능이 있는 뉴스 카드 표시"""
    with st.container(border=True, height=450):
        # 선택 체크박스
        is_selected = st.checkbox("선택", key=f"select_news_{index}", value=index in st.session_state.selected_news_indices)
        
        if is_selected and index not in st.session_state.selected_news_indices:
            st.session_state.selected_news_indices.append(index)
        elif not is_selected and index in st.session_state.selected_news_indices:
            st.session_state.selected_news_indices.remove(index)
        
        # 카드 헤더
        title = news.get('title', '').replace('<b>', '').replace('</b>', '')
        st.markdown(f"### 📰 {title[:60]}{'...' if len(title) > 60 else ''}")
        
        # 날짜와 링크
        col1, col2 = st.columns([2, 1])
        with col1:
            pub_date = news.get('pubDate', '')
            if pub_date:
                try:
                    date_obj = datetime.strptime(pub_date, "%a, %d %b %Y %H:%M:%S %z")
                    formatted_date = date_obj.strftime("%m/%d %H:%M")
                    st.caption(f"📅 {formatted_date}")
                except:
                    st.caption(f"📅 {pub_date}")
        
        with col2:
            st.link_button("🔗 기사 보기", news.get('link', '#'))
        
        # 설명
        description = news.get('description', '')
        if description:
            st.write(f"📝 {description[:100]}{'...' if len(description) > 100 else ''}")
        
        # 이미지 썸네일
        image_url = extract_article_image(news.get('link', ''))
        if image_url:
            try:
                st.image(image_url, caption="기사 이미지", use_column_width=True)
            except:
                st.markdown("🖼️ 이미지 로드 실패")
        else:
            st.markdown("🖼️ 이미지 없음")

def create_blog_posts_from_selected_news(selected_news):
    """선택된 뉴스로부터 게시글 생성"""
    with st.spinner("게시글 생성 중..."):
        # SKMS 문서 읽기
        skms_content = read_skms_document()
        
        for news in selected_news:
            # 기사 본문 크롤링
            article_content = crawl_article_with_firecrawl(news['link'])
            
            if article_content:
                # 게시글 생성
                blog_post = generate_blog_post_with_gemini(
                    news['title'], 
                    article_content, 
                    skms_content
                )
                
                if blog_post:
                    # 미리보기 표시
                    st.subheader(f"📝 {news['title']}")
                    st.markdown(blog_post)
                    
                    # 발행 여부 확인 (중복 체크)
                    spreadsheet = connect_google_sheets()
                    is_already_published = False
                    if spreadsheet:
                        try:
                            blog_posts_ws = get_or_create_worksheet(
                                spreadsheet,
                                "blog_posts",
                                ["post_id", "created_at", "news_title", "news_link", "full_content", "skms_content", "final_post"]
                            )
                            existing_posts = blog_posts_ws.get_all_records()
                            is_already_published = any(
                                post.get('news_link') == news['link'] for post in existing_posts
                            )
                        except:
                            pass
                    
                    # 이미 발행된 경우 건너뛰기
                    if is_already_published:
                        st.info(f"✅ 이미 발행된 게시글입니다: {news['title'][:50]}...")
                    else:
                        # 자동으로 구글 시트에 저장
                        try:
                            spreadsheet = connect_google_sheets()
                            if spreadsheet:
                                blog_posts_worksheet = get_or_create_worksheet(
                                    spreadsheet,
                                    "blog_posts",
                                    ["post_id", "created_at", "news_title", "news_link", "full_content", "skms_content", "final_post"]
                                )
                                
                                post_id = f"post_{int(time.time())}"
                                created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                                
                                row_data = [
                                    post_id,
                                    created_at,
                                    news['title'],
                                    news['link'],
                                    article_content,
                                    skms_content,
                                    blog_post
                                ]
                                blog_posts_worksheet.append_row(row_data)
                                
                                st.success(f"✅ 게시글이 발행되었습니다! (ID: {post_id})")
                                st.balloons()
                                
                                # 캐시 무효화
                                connect_google_sheets.clear()
                        except Exception as e:
                            st.error(f"❌ 게시글 발행 실패: {str(e)}")
        
        # 선택 초기화
        st.session_state.selected_news_indices = []
        st.session_state.show_news_selection = False

def display_blog_post_card(record):
    """블로그 게시글 카드 표시 - 개선된 버전"""
    post_id = record.get('post_id', '')
    
    # 자세히 보기 모드 체크
    if st.session_state.get(f"view_post_{post_id}", False):
        # 전체 화면 상세보기 모드
        st.markdown("---")
        
        # 뒤로가기 버튼
        col1, col2 = st.columns([1, 10])
        with col1:
            if st.button("← 목록으로", key=f"back_{post_id}"):
                # 다른 모든 게시글의 view 상태도 초기화
                for key in list(st.session_state.keys()):
                    if key.startswith("view_post_"):
                        st.session_state[key] = False
                st.rerun()
        
        # 게시글 상세 내용 전체 표시
        title = record.get('news_title', '제목 없음')
        created_at = record.get('created_at', '날짜 없음')
        news_link = record.get('news_link', '')
        content = record.get('final_post', '내용 없음')
        
        # 상세 헤더
        col1, col2 = st.columns([3, 1])
        with col1:
            st.markdown(f"## 📖 {title}")
        with col2:
            st.caption(f"📅 {created_at}")
        
        # 원본 기사 이미지 추출 및 표시
        if news_link:
            image_url = extract_article_image(news_link)
            if image_url:
                try:
                    st.image(image_url, caption="원본 기사 이미지", use_column_width=True)
                except:
                    st.markdown("🖼️ 이미지 로드 실패")
            else:
                st.markdown("🖼️ 이미지 없음")
            
            st.link_button("🔗 원본 기사 보기", news_link)
        
        st.markdown("---")
        st.markdown("**📖 게시글 내용:**")
        st.markdown(content)
        
        return
    
    # 일반 카드 모드
    with st.container(border=True, height=500):
        # 카드 헤더
        col1, col2 = st.columns([3, 1])
        with col1:
            title = record.get('news_title', '제목 없음')
            st.markdown(f"### 📖 {title}")
        with col2:
            created_at = record.get('created_at', '날짜 없음')
            st.caption(f"📅 {created_at}")
        
        # 원본 기사 이미지 추출 및 표시
        news_link = record.get('news_link', '')
        if news_link:
            image_url = extract_article_image(news_link)
            if image_url:
                try:
                    st.image(image_url, caption="원본 기사 이미지", use_column_width=True)
                except:
                    st.markdown("🖼️ 이미지 로드 실패")
            else:
                st.markdown("🖼️ 이미지 없음")
        
        # 원본 링크와 액션 버튼
        col1, col2 = st.columns([2, 1])
        with col1:
            st.link_button("🔗 원본 기사 보기", news_link)
        with col2:
            # 자세히 보기 버튼
            if st.button("📖 자세히 보기", key=f"view_{post_id}", use_container_width=True):
                st.session_state[f"view_post_{post_id}"] = True
                st.rerun()
        
        # 게시글 내용 미리보기
        content = record.get('final_post', '내용 없음')
        preview = content[:300] + '...' if len(content) > 300 else content
        st.markdown(f"**미리보기:** {preview}")

def show_admin_view():
    """관리자용 뷰"""
    # 관리자 페이지 헤더
    st.markdown("""
    <div style="text-align: center; padding: 1.5rem 0; background: linear-gradient(135deg, #ff6b6b 0%, #ee5a24 100%); 
                border-radius: 15px; margin-bottom: 2rem; color: white;">
        <h1 style="margin: 0; font-size: 2rem;">🔧 관리자 페이지</h1>
        <p style="margin: 0.5rem 0 0 0; font-size: 1rem; opacity: 0.9;">SKMS 뉴스레터 관리 시스템</p>
    </div>
    """, unsafe_allow_html=True)
    
    # 비밀번호 인증
    if 'authenticated' not in st.session_state:
        st.session_state.authenticated = False
    
    if not st.session_state.authenticated:
        # 로그인 폼
        with st.container(border=True):
            st.markdown("### 🔐 관리자 인증")
            col1, col2 = st.columns([2, 1])
            with col1:
                password = st.text_input("관리자 비밀번호", type="password", placeholder="비밀번호를 입력하세요")
            with col2:
                st.write("")  # 공간 확보
                st.write("")  # 공간 확보
                if st.button("로그인", type="primary", use_container_width=True):
                    if password == ADMIN_PASSWORD:
                        st.session_state.authenticated = True
                        st.rerun()
                    else:
                        st.error("❌ 비밀번호가 올바르지 않습니다.")
        return
    
    # 로그아웃 버튼
    col1, col2 = st.columns([1, 4])
    with col1:
        if st.button("🚪 로그아웃", type="secondary"):
            st.session_state.authenticated = False
            st.rerun()
    with col2:
        st.success("✅ 관리자로 로그인됨")
    
    # 관리자 기능들
    tab1, tab2, tab3 = st.tabs(["📰 뉴스 수집", "📋 게시글 관리", "📊 통계"])
    
    with tab1:
        st.subheader("📰 뉴스 수집 및 게시글 생성")
        
        # 뉴스 수집 설정
        col1, col2 = st.columns([2, 1])
        with col1:
            days = st.slider("수집 기간 (일)", min_value=1, max_value=30, value=7, help="최근 몇 일간의 뉴스를 수집할지 선택하세요")
        with col2:
            st.write("")  # 공간 확보
            st.write("")  # 공간 확보
        
        if st.button("🔄 SK 뉴스 수집 시작", type="primary", use_container_width=True):
            with st.status("뉴스 수집 진행 중...", expanded=True) as status:
                st.write("📡 네이버 뉴스 API 호출 중...")
                news_data = fetch_naver_news()
                if news_data:
                    st.write(f"🔍 최근 {days}일간 뉴스 필터링 중...")
                    filtered_news = filter_news_by_date(news_data, days=days)
                    
                    if filtered_news:
                        st.write(f"✅ 1차 필터링: {len(filtered_news)}개 뉴스 발견")
                        
                        st.write("🏢 SK 키워드 필터링 중...")
                        sk_news = filter_sk_news(filtered_news)
                        st.write(f"✅ SK 키워드 필터링: {len(sk_news)}개 뉴스 남음")
                        
                        # 구글 시트에 저장
                        st.write("💾 구글 시트에 저장 중...")
                        spreadsheet = connect_google_sheets()
                        if spreadsheet:
                            news_worksheet = get_or_create_worksheet(
                                spreadsheet,
                                "news_list",
                                ["timestamp", "title", "link", "description", "pubDate", "status"]
                            )
                            
                            for news in sk_news:
                                news_worksheet.append_row([
                                    datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                    news['title'],
                                    news['link'],
                                    news['description'],
                                    news['pubDate'],
                                    "pending"
                                ])
                        
                        status.update(label="✅ 뉴스 수집 완료!", state="complete", expanded=False)
                        st.success(f"✅ {len(sk_news)}개의 SK 관련 뉴스를 수집했습니다!")
                        
                        # 세션 상태에 저장
                        st.session_state.news_list = sk_news
                        st.session_state.show_news_selection = True
                    else:
                        status.update(label="⚠️ 수집된 뉴스 없음", state="error", expanded=False)
                        st.warning("수집된 뉴스가 없습니다.")
                else:
                    status.update(label="❌ 뉴스 수집 실패", state="error", expanded=False)
                    st.error("뉴스 수집에 실패했습니다.")
        
        # 뉴스 선택 및 게시글 생성 섹션
        if st.session_state.get('show_news_selection', False) and 'news_list' in st.session_state:
            news_list = st.session_state.news_list
            
            st.markdown("---")
            st.markdown("### 📋 뉴스 선택 및 게시글 생성")
            st.info(f"총 {len(news_list)}개의 뉴스 중에서 게시글을 생성할 뉴스를 선택하세요.")
            
            # 선택된 뉴스 추적
            if 'selected_news_indices' not in st.session_state:
                st.session_state.selected_news_indices = []
            
            # 뉴스 목록을 카드 형식으로 표시 (일반뷰와 동일한 디자인)
            for i in range(0, len(news_list), 2):
                cols = st.columns(2)
                for j, col in enumerate(cols):
                    if i + j < len(news_list):
                        news = news_list[i + j]
                        with col:
                            display_news_card_with_selection(news, i + j)
            
            # 선택된 뉴스 요약 및 게시글 생성
            if st.session_state.selected_news_indices:
                selected_news = [news_list[i] for i in st.session_state.selected_news_indices]
                st.success(f"✅ {len(selected_news)}개의 뉴스가 선택되었습니다.")
                
                # 선택된 뉴스 미리보기
                with st.expander("📋 선택된 뉴스 미리보기"):
                    for i, news in enumerate(selected_news):
                        title = news.get('title', '').replace('<b>', '').replace('</b>', '')
                        st.write(f"**{i+1}.** {title}")
                
                # 게시글 생성 버튼
                col1, col2, col3 = st.columns([1, 2, 1])
                with col2:
                    if st.button("🚀 선택한 기사로 게시글 생성", type="primary", use_container_width=True):
                        create_blog_posts_from_selected_news(selected_news)
            else:
                st.info("📝 게시글을 생성할 뉴스를 선택해주세요.")
    
    with tab2:
        st.subheader("📋 게시글 관리")
        
        # 발행된 게시글 목록 표시
        spreadsheet = connect_google_sheets()
        if spreadsheet:
            try:
                blog_posts_worksheet = get_or_create_worksheet(
                    spreadsheet,
                    "blog_posts",
                    ["post_id", "created_at", "news_title", "news_link", "full_content", "skms_content", "final_post"]
                )
                
                records = blog_posts_worksheet.get_all_records()
                
                if records:
                    # 게시글 통계
                    col1, col2, col3, col4 = st.columns(4)
                    with col1:
                        st.metric("총 게시글", len(records))
                    with col2:
                        # 최근 7일 게시글 수
                        recent_count = len([r for r in records if 
                                          (datetime.now() - datetime.strptime(r.get('created_at', '2020-01-01'), '%Y-%m-%d %H:%M:%S')).days <= 7])
                        st.metric("최근 7일", recent_count)
                    with col3:
                        # 이번 달 게시글 수
                        current_month = datetime.now().month
                        month_count = len([r for r in records if 
                                         datetime.strptime(r.get('created_at', '2020-01-01'), '%Y-%m-%d %H:%M:%S').month == current_month])
                        st.metric("이번 달", month_count)
                    with col4:
                        # 평균 게시글 길이
                        avg_length = sum(len(r.get('final_post', '')) for r in records) // len(records) if records else 0
                        st.metric("평균 길이", f"{avg_length:,}자")
                    
                    st.markdown("---")
                    
                    # 게시글 목록
                    for record in records:
                        with st.container(border=True):
                            col1, col2, col3 = st.columns([3, 1, 1])
                            with col1:
                                title = record.get('news_title', '제목 없음')
                                created_at = record.get('created_at', '날짜 없음')
                                st.markdown(f"### 📰 {title}")
                                st.caption(f"📅 {created_at}")
                            with col2:
                                st.link_button("🔗 원본 기사", record.get('news_link', '#'))
                            with col3:
                                if st.button("📖 상세보기", key=f"view_{record.get('post_id', '')}", use_container_width=True):
                                    st.session_state[f"view_post_{record.get('post_id', '')}"] = not st.session_state.get(f"view_post_{record.get('post_id', '')}", False)
                            
                            # 상세보기 토글
                            if st.session_state.get(f"view_post_{record.get('post_id', '')}", False):
                                st.markdown("---")
                                st.write(f"**게시글 ID:** {record.get('post_id', 'ID 없음')}")
                                st.markdown("**게시글 내용:**")
                                st.markdown(record.get('final_post', '내용 없음'))
                                
                                # 관리 버튼
                                col1, col2 = st.columns(2)
                                with col1:
                                    if st.button("✏️ 수정", key=f"edit_{record.get('post_id', '')}", use_container_width=True):
                                        st.info("수정 기능은 추후 구현 예정입니다.")
                                with col2:
                                    if st.button("🗑️ 삭제", key=f"delete_{record.get('post_id', '')}", use_container_width=True):
                                        st.info("삭제 기능은 추후 구현 예정입니다.")
                else:
                    st.markdown("""
                    <div style="text-align: center; padding: 3rem; background-color: #f8f9fa; 
                                border-radius: 15px; border: 2px dashed #dee2e6;">
                        <h3 style="color: #6c757d; margin-bottom: 1rem;">📝 게시글이 없습니다</h3>
                        <p style="color: #6c757d; margin: 0;">아직 발행된 게시글이 없습니다.</p>
                    </div>
                    """, unsafe_allow_html=True)
                    
            except Exception as e:
                st.error(f"게시글 관리 로드 실패: {str(e)}")
    
    with tab3:
        st.subheader("📊 통계")
        
        # 통계 데이터 수집
        spreadsheet = connect_google_sheets()
        if spreadsheet:
            try:
                blog_posts_worksheet = get_or_create_worksheet(
                    spreadsheet,
                    "blog_posts",
                    ["post_id", "created_at", "news_title", "news_link", "full_content", "skms_content", "final_post"]
                )
                
                records = blog_posts_worksheet.get_all_records()
                
                if records:
                    # 기본 통계
                    col1, col2 = st.columns(2)
                    
                    with col1:
                        st.markdown("### 📈 게시글 통계")
                        
                        # 날짜별 게시글 수
                        dates = [datetime.strptime(r.get('created_at', '2020-01-01'), '%Y-%m-%d %H:%M:%S').date() for r in records]
                        date_counts = {}
                        for date in dates:
                            date_counts[date] = date_counts.get(date, 0) + 1
                        
                        if date_counts:
                            import pandas as pd
                            df = pd.DataFrame(list(date_counts.items()), columns=['날짜', '게시글 수'])
                            df = df.sort_values('날짜')
                            
                            st.line_chart(df.set_index('날짜'))
                    
                    with col2:
                        st.markdown("### 📊 요약 통계")
                        
                        # 총 게시글 수
                        total_posts = len(records)
                        st.metric("총 게시글 수", total_posts)
                        
                        # 최근 활동
                        recent_posts = [r for r in records if 
                                      (datetime.now() - datetime.strptime(r.get('created_at', '2020-01-01'), '%Y-%m-%d %H:%M:%S')).days <= 7]
                        st.metric("최근 7일 게시글", len(recent_posts))
                        
                        # 평균 게시글 길이
                        avg_length = sum(len(r.get('final_post', '')) for r in records) // len(records) if records else 0
                        st.metric("평균 게시글 길이", f"{avg_length:,}자")
                        
                        # 가장 긴 게시글
                        longest_post = max(records, key=lambda x: len(x.get('final_post', '')))
                        st.metric("가장 긴 게시글", f"{len(longest_post.get('final_post', '')):,}자")
                    
                    # 게시글 목록 (최신순)
                    st.markdown("### 📋 최신 게시글 목록")
                    recent_records = sorted(records, key=lambda x: x.get('created_at', ''), reverse=True)[:10]
                    
                    for i, record in enumerate(recent_records):
                        with st.container(border=True):
                            col1, col2, col3 = st.columns([4, 1, 1])
                            with col1:
                                title = record.get('news_title', '제목 없음')
                                created_at = record.get('created_at', '날짜 없음')
                                st.write(f"**{i+1}.** {title}")
                                st.caption(f"📅 {created_at}")
                            with col2:
                                st.caption(f"📝 {len(record.get('final_post', '')):,}자")
                            with col3:
                                st.link_button("🔗 보기", record.get('news_link', '#'))
                else:
                    st.info("통계를 표시할 게시글이 없습니다.")
                    
            except Exception as e:
                st.error(f"통계 로드 실패: {str(e)}")
        else:
            st.error("구글 시트에 연결할 수 없습니다.")

if __name__ == "__main__":
    main()
