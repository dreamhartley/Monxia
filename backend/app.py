"""
Flask 后端 API 服务
适配 React 前端的前后端分离架构
支持同时运行后端 API 和前端静态文件服务
"""
from flask import Flask, request, jsonify, send_from_directory, send_file, session, Response
from flask_cors import CORS
from werkzeug.utils import secure_filename
from functools import wraps
import json
import os
import shutil
import tempfile
import zipfile
import uuid
import sqlite3
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
import logging
from PIL import Image, ImageOps

logging.basicConfig(level=logging.INFO)

from config_db import (
    init_config_db, get_secret_key, get_admin_username,
    verify_password, update_admin_credentials,
    get_danbooru_config, update_danbooru_config,
    get_data_source, update_data_source,
    get_gelbooru_config, update_gelbooru_config, clear_gelbooru_config,
    CONFIG_DATABASE_PATH,
)

# 初始化配置数据库
init_config_db()

from database import (
    init_db, get_all_categories, create_category, update_category, get_all_artists,
    get_artists_by_category, create_artist, update_artist, delete_artist,
    get_artist_by_id, get_db, check_artist_exists,
    get_all_artists_for_dedup, batch_create_artists, batch_update_artists,
    get_all_presets, get_preset_by_id, create_preset, update_preset_record,
    delete_preset_record, count_preset_images, add_preset_image,
    delete_preset_image, upsert_preset_by_name,
    DATABASE_PATH,
)
from utils import (
    auto_complete_artist,
    fetch_post_counts_batch, fetch_post_counts_streaming,
    IMAGES_DIR, BACKGROUNDS_DIR, PRESET_IMAGES_DIR
)
from booru_base import BooruConfigError, BooruError
from booru_links import normalize_source, sync_links, SOURCE_DANBOORU, SOURCE_GELBOORU

DATA_DIR = IMAGES_DIR.parent
IMAGE_DATA_DIRS = ('artist_images', 'preset_images', 'backgrounds')
ALREADY_COMPRESSED_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.webp'}

# 前端静态文件目录
FRONTEND_DIST_DIR = Path(__file__).parent / 'dist'

app = Flask(__name__, static_folder=None)

# 配置Flask（使用数据库中的 SECRET_KEY）
app.config['SECRET_KEY'] = get_secret_key()
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SECURE'] = True
app.config['PERMANENT_SESSION_LIFETIME'] = 86400 * 7

# 配置CORS，支持React前端开发服务器
# 前端可能运行在 3000 (Create React App) 或 5173 (Vite) 端口
CORS(app,
     supports_credentials=True,
     origins=[
         'http://localhost:3000',
         'http://127.0.0.1:3000',
         'http://localhost:5173',
         'http://127.0.0.1:5173',
         'http://localhost:5174',
         'http://127.0.0.1:5174',
     ],
     allow_headers=['Content-Type', 'Authorization'],
     methods=['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS'])

# 每次请求时刷新 session，确保活跃用户不会被登出
@app.before_request
def refresh_session():
    session.permanent = True
    session.modified = True

# 登录验证装饰器
def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if not session.get('logged_in'):
            return jsonify({"success": False, "error": "未登录"}), 401
        return f(*args, **kwargs)
    return decorated_function

# 允许的图片格式
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

# 初始化数据库
init_db()

# -------------------------------
# 图片文件服务
# -------------------------------

@app.route('/images/<path:filename>')
def serve_image(filename):
    """提供画师示例图片"""
    return send_from_directory(IMAGES_DIR, filename)

@app.route('/backgrounds/<path:filename>')
def serve_background(filename):
    """提供登录背景图片"""
    return send_from_directory(BACKGROUNDS_DIR, filename)

@app.route('/preset-images/<path:filename>')
def serve_preset_image(filename):
    """提供画师串参考图"""
    return send_from_directory(PRESET_IMAGES_DIR, filename)

# -------------------------------
# 认证 API
# -------------------------------

@app.route('/api/login', methods=['POST'])
def api_login():
    """登录"""
    try:
        data = request.json
        username = data.get('username', '')
        password = data.get('password', '')

        if verify_password(username, password):
            session.permanent = True  # 设置 session 为永久
            session['logged_in'] = True
            session['username'] = username
            return jsonify({"success": True, "message": "登录成功"})
        else:
            return jsonify({"success": False, "error": "用户名或密码错误"}), 401
    except Exception as e:
        logging.error(f"登录失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/logout', methods=['POST'])
def api_logout():
    """登出"""
    session.clear()
    return jsonify({"success": True, "message": "已登出"})

@app.route('/api/check-auth', methods=['GET'])
def api_check_auth():
    """检查登录状态"""
    if session.get('logged_in'):
        return jsonify({"success": True, "data": {"logged_in": True, "username": session.get('username')}})
    else:
        return jsonify({"success": True, "data": {"logged_in": False}})

@app.route('/api/account/update', methods=['POST'])
@login_required
def api_update_account():
    """修改管理员账户信息"""
    try:
        data = request.json
        current_password = data.get('current_password', '')
        new_username = data.get('new_username', '').strip() or None
        new_password = data.get('new_password', '').strip() or None

        if not current_password:
            return jsonify({"success": False, "error": "请输入当前密码"}), 400

        result = update_admin_credentials(
            current_password=current_password,
            new_username=new_username,
            new_password=new_password
        )

        if result['success']:
            # 如果用户名更新了，同时更新 session
            if new_username:
                session['username'] = new_username
            return jsonify({"success": True, "message": result['message']})
        else:
            return jsonify({"success": False, "error": result['error']}), 400
    except Exception as e:
        logging.error(f"更新账户失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/account/info', methods=['GET'])
@login_required
def api_get_account_info():
    """获取当前账户信息"""
    try:
        username = get_admin_username()
        return jsonify({"success": True, "data": {"username": username}})
    except Exception as e:
        logging.error(f"获取账户信息失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

# -------------------------------
# Danbooru API 配置
# -------------------------------

@app.route('/api/settings/danbooru', methods=['GET'])
@login_required
def api_get_danbooru_config():
    """获取 Danbooru API 配置"""
    try:
        config = get_danbooru_config()
        # 隐藏 API Key 的大部分内容
        masked_key = _mask_secret(config.get('api_key', ''))

        return jsonify({
            "success": True,
            "data": {
                "username": config.get('username', ''),
                "api_key_masked": masked_key,
                "has_config": bool(config.get('username') and config.get('api_key'))
            }
        })
    except Exception as e:
        logging.error(f"获取 Danbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/danbooru', methods=['POST'])
@login_required
def api_update_danbooru_config():
    """更新 Danbooru API 配置"""
    try:
        data = request.json
        username = data.get('username', '').strip()
        api_key = data.get('api_key', '').strip()

        result = update_danbooru_config(username, api_key)

        if result.get('success'):
            return jsonify(result)
        else:
            return jsonify(result), 400
    except Exception as e:
        logging.error(f"更新 Danbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/danbooru', methods=['DELETE'])
@login_required
def api_clear_danbooru_config():
    """清除 Danbooru API 配置"""
    try:
        result = update_danbooru_config('', '')
        return jsonify({"success": True, "message": "Danbooru API 配置已清除"})
    except Exception as e:
        logging.error(f"清除 Danbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# -------------------------------
# 数据来源与 Gelbooru API 配置
# -------------------------------

def _mask_secret(value: str) -> str:
    """对 API Key 之类的敏感串打码（长度固定，避免超长 Key 撑破布局）"""
    if not value:
        return ''
    if len(value) <= 12:
        return '*' * len(value)
    stars = '*' * min(len(value) - 8, 8)
    return f"{value[:4]}{stars}{value[-4:]}"


def _build_source_payload() -> dict:
    """组装数据来源 + 两边凭据状态"""
    source = get_data_source()
    danbooru = get_danbooru_config() or {}
    gelbooru = get_gelbooru_config() or {}

    danbooru_configured = bool(danbooru.get('username') and danbooru.get('api_key'))
    gelbooru_configured = bool(gelbooru.get('user_id') and gelbooru.get('api_key'))

    return {
        "source": source,
        "danbooru": {
            "configured": danbooru_configured,
            "username": danbooru.get('username', ''),
            "api_key_masked": _mask_secret(danbooru.get('api_key', '')),
        },
        "gelbooru": {
            "configured": gelbooru_configured,
            "user_id": gelbooru.get('user_id', ''),
            "api_key_masked": _mask_secret(gelbooru.get('api_key', '')),
        },
        # 当前来源是否可用：Danbooru 允许匿名抓取；Gelbooru 必须配置凭据
        "ready": True if source == SOURCE_DANBOORU else gelbooru_configured,
    }


@app.route('/api/settings/data-source', methods=['GET'])
@login_required
def api_get_data_source():
    """获取当前数据来源及两边凭据状态"""
    try:
        return jsonify({"success": True, "data": _build_source_payload()})
    except Exception as e:
        logging.error(f"获取数据来源失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/data-source', methods=['PUT'])
@login_required
def api_update_data_source():
    """切换数据来源（不触发重新抓取）"""
    try:
        data = request.json or {}
        source = normalize_source(data.get('source'))
        if data.get('source') and source != data.get('source').strip().lower():
            return jsonify({"success": False, "error": "不支持的数据来源"}), 400

        result = update_data_source(source)
        if not result.get('success'):
            return jsonify(result), 400

        payload = _build_source_payload()
        if not payload['ready']:
            payload['warning'] = "当前数据来源还缺少 API 凭据，抓取会失败，请先填写"
        return jsonify({"success": True, "message": result.get('message', '数据来源已更新'), "data": payload})
    except Exception as e:
        logging.error(f"更新数据来源失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/gelbooru', methods=['GET'])
@login_required
def api_get_gelbooru_config():
    """获取 Gelbooru API 配置"""
    try:
        config = get_gelbooru_config() or {}
        return jsonify({
            "success": True,
            "data": {
                "user_id": config.get('user_id', ''),
                "api_key_masked": _mask_secret(config.get('api_key', '')),
                "has_config": bool(config.get('user_id') and config.get('api_key')),
            }
        })
    except Exception as e:
        logging.error(f"获取 Gelbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/gelbooru', methods=['POST'])
@login_required
def api_update_gelbooru_config():
    """更新 Gelbooru API 配置"""
    try:
        data = request.json or {}
        user_id = str(data.get('user_id', '')).strip()
        api_key = str(data.get('api_key', '')).strip()

        if not user_id or not api_key:
            return jsonify({"success": False, "error": "User ID 与 API Key 都需要填写"}), 400

        result = update_gelbooru_config(user_id, api_key)
        if not result.get('success'):
            return jsonify(result), 400
        return jsonify(result)
    except Exception as e:
        logging.error(f"更新 Gelbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/gelbooru', methods=['DELETE'])
@login_required
def api_clear_gelbooru_config():
    """清除 Gelbooru API 配置"""
    try:
        clear_gelbooru_config()
        return jsonify({"success": True, "message": "Gelbooru API 配置已清除"})
    except Exception as e:
        logging.error(f"清除 Gelbooru 配置失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/settings/gelbooru/test', methods=['POST'])
@login_required
def api_test_gelbooru_config():
    """用已保存的凭据做一次真实请求，验证是否可用"""
    import asyncio

    from gelbooru_client import GelbooruClient

    config = get_gelbooru_config() or {}
    if not config.get('user_id') or not config.get('api_key'):
        return jsonify({"success": False, "error": "尚未配置 Gelbooru 凭据"}), 400

    async def _probe():
        client = GelbooruClient(config['user_id'], config['api_key'], concurrency=1)
        await client.start()
        try:
            return await client.check_credentials()
        finally:
            await client.close()

    try:
        result = asyncio.run(_probe())
        return jsonify({"success": True, "data": result})
    except BooruError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:
        logging.error(f"测试 Gelbooru 凭据失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# -------------------------------
# 分类管理 API
# -------------------------------

@app.route('/api/categories', methods=['GET'])
@login_required
def api_get_categories():
    """获取所有分类"""
    try:
        categories = get_all_categories()
        return jsonify({"success": True, "data": categories})
    except Exception as e:
        logging.error(f"获取分类失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/categories', methods=['POST'])
@login_required
def api_create_category():
    """创建新分类"""
    try:
        data = request.json
        name = data.get('name', '').strip()

        if not name:
            return jsonify({"success": False, "error": "分类名称不能为空"}), 400

        category_id = create_category(name)
        return jsonify({"success": True, "data": {"id": category_id, "name": name}})
    except Exception as e:
        logging.error(f"创建分类失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/categories/<int:category_id>', methods=['PUT'])
@login_required
def api_update_category(category_id):
    """更新分类"""
    try:
        data = request.json
        name = data.get('name', '').strip()

        if not name:
            return jsonify({"success": False, "error": "分类名称不能为空"}), 400

        success = update_category(category_id, name)
        if success:
            return jsonify({"success": True, "data": {"id": category_id, "name": name}})
        else:
            return jsonify({"success": False, "error": "分类不存在"}), 404
    except Exception as e:
        logging.error(f"更新分类失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/categories/<int:category_id>', methods=['DELETE'])
@login_required
def api_delete_category(category_id):
    """删除分类"""
    try:
        with get_db() as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM categories WHERE id = ?", (category_id,))
            if cursor.rowcount > 0:
                return jsonify({"success": True})
            else:
                return jsonify({"success": False, "error": "分类不存在"}), 404
    except Exception as e:
        logging.error(f"删除分类失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

# -------------------------------
# 画师管理 API
# -------------------------------

@app.route('/api/artists', methods=['GET'])
@login_required
def api_get_artists():
    """获取所有画师或按分类获取"""
    try:
        category_id = request.args.get('category_id', type=int)

        if category_id:
            artists = get_artists_by_category(category_id)
        else:
            artists = get_all_artists()

        return jsonify({"success": True, "data": artists})
    except Exception as e:
        logging.error(f"获取画师失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/artists/<int:artist_id>', methods=['GET'])
@login_required
def api_get_artist(artist_id):
    """获取单个画师信息"""
    try:
        artist = get_artist_by_id(artist_id)
        if artist:
            return jsonify({"success": True, "data": artist})
        else:
            return jsonify({"success": False, "error": "画师不存在"}), 404
    except Exception as e:
        logging.error(f"获取画师失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/artists', methods=['POST'])
@login_required
def api_create_artist():
    """创建新画师（支持多分类）"""
    try:
        data = request.json
        category_ids = data.get('category_ids', [])

        # 兼容旧的 category_id 字段
        if not category_ids and data.get('category_id'):
            category_ids = [data.get('category_id')]

        # 验证：必须至少选择一个分类
        if not category_ids:
            return jsonify({"success": False, "error": "必须至少选择一个分类"}), 400

        # 验证：必须至少填写一个名称（NOOB或NAI）
        name_noob = data.get('name_noob', '').strip()
        name_nai = data.get('name_nai', '').strip()

        if not name_noob and not name_nai:
            return jsonify({"success": False, "error": "画师名称（NOOB或NAI格式）至少需要填写一个"}), 400

        danbooru_link = data.get('danbooru_link', '').strip()
        gelbooru_link = data.get('gelbooru_link', '').strip()
        notes = data.get('notes', '').strip()
        image_example = data.get('image_example', '').strip()
        skip_danbooru = data.get('skip_danbooru', False)

        # 自动补全名称与两个站点的链接
        name_noob, name_nai, danbooru_link, gelbooru_link = auto_complete_artist(
            name_noob, name_nai, danbooru_link, gelbooru_link
        )

        # 检查重复
        existing_artist = check_artist_exists(name_noob, name_nai, danbooru_link)
        if existing_artist:
            exist_name = existing_artist.get('name_noob') or existing_artist.get('name_nai') or '未知'
            return jsonify({
                "success": False,
                "error": f"画师已存在: {exist_name} (ID: {existing_artist['id']})",
                "data": existing_artist
            }), 409

        artist_id = create_artist(
            category_ids=category_ids,
            name_noob=name_noob,
            name_nai=name_nai,
            danbooru_link=danbooru_link,
            gelbooru_link=gelbooru_link,
            notes=notes,
            image_example=image_example,
            skip_danbooru=skip_danbooru
        )

        artist = get_artist_by_id(artist_id)
        return jsonify({"success": True, "data": artist})
    except Exception as e:
        logging.error(f"创建画师失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/artists/<int:artist_id>', methods=['PUT'])
@login_required
def api_update_artist(artist_id):
    """更新画师信息（支持多分类）"""
    try:
        data = request.json

        # 如果需要自动补全
        if data.get('auto_complete', False):
            artist = get_artist_by_id(artist_id)
            if artist:
                name_noob = data.get('name_noob', artist.get('name_noob', ''))
                name_nai = data.get('name_nai', artist.get('name_nai', ''))
                danbooru_link = data.get('danbooru_link', artist.get('danbooru_link', ''))
                gelbooru_link = data.get('gelbooru_link', artist.get('gelbooru_link', ''))

                name_noob, name_nai, danbooru_link, gelbooru_link = auto_complete_artist(
                    name_noob, name_nai, danbooru_link, gelbooru_link
                )

                data['name_noob'] = name_noob
                data['name_nai'] = name_nai
                data['danbooru_link'] = danbooru_link
                data['gelbooru_link'] = gelbooru_link

        # 移除不需要的字段
        data.pop('auto_complete', None)

        # 处理分类更新
        category_ids = data.get('category_ids', None)
        if category_ids is not None:
            data['category_ids'] = category_ids

        # 兼容旧的 category_id 字段
        if 'category_id' in data and category_ids is None:
            data['category_ids'] = [data['category_id']]
            data.pop('category_id')

        success = update_artist(artist_id, **data)

        if success:
            artist = get_artist_by_id(artist_id)
            return jsonify({"success": True, "data": artist})
        else:
            return jsonify({"success": False, "error": "更新失败"}), 400
    except Exception as e:
        logging.error(f"更新画师失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/artists/<int:artist_id>', methods=['DELETE'])
@login_required
def api_delete_artist(artist_id):
    """删除画师"""
    try:
        # 删除对应的图片文件
        artist = get_artist_by_id(artist_id)
        if artist and artist.get('image_example'):
            image_path = IMAGES_DIR / artist['image_example']
            if image_path.exists():
                image_path.unlink()
                logging.info(f"删除图片文件: {artist['image_example']}")

        success = delete_artist(artist_id)
        if success:
            return jsonify({"success": True})
        else:
            return jsonify({"success": False, "error": "画师不存在"}), 404
    except Exception as e:
        logging.error(f"删除画师失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/artists/<int:artist_id>/upload-image', methods=['POST'])
@login_required
def api_upload_artist_image(artist_id):
    """上传画师示例图片"""
    try:
        # 检查画师是否存在
        artist = get_artist_by_id(artist_id)
        if not artist:
            return jsonify({"success": False, "error": "画师不存在"}), 404

        # 检查文件
        if 'file' not in request.files:
            return jsonify({"success": False, "error": "未上传文件"}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({"success": False, "error": "未选择文件"}), 400

        if not allowed_file(file.filename):
            return jsonify({"success": False, "error": "不支持的文件格式"}), 400

        # 删除旧图片
        if artist.get('image_example'):
            old_image_path = IMAGES_DIR / artist['image_example']
            if old_image_path.exists():
                old_image_path.unlink()
                logging.info(f"删除旧图片: {artist['image_example']}")

        # 优先使用UUID作为文件名，统一保存为 .jpg
        artist_identifier = artist.get('uuid') or str(artist_id)
        filename = f"{artist_identifier}.jpg"
        filepath = IMAGES_DIR / filename

        # 使用 Pillow 处理图片
        try:
            # 读取上传的文件内容
            file_content = file.read()
            with Image.open(BytesIO(file_content)) as img:
                # 转换为 RGB 模式
                if img.mode in ('RGBA', 'P', 'LA'):
                    img = img.convert('RGB')
                
                # 保存为 JPEG，质量 80%
                img.save(filepath, 'JPEG', quality=80, optimize=True)
                logging.info(f"上传并转换图片: {filename}")
        except Exception as e:
            logging.error(f"图片处理失败: {e}")
            return jsonify({"success": False, "error": "无效的图片文件"}), 400

        # 更新数据库
        update_artist(artist_id, image_example=filename)

        return jsonify({
            "success": True,
            "data": {
                "filename": filename,
                "url": f"/images/{filename}"
            }
        })

    except Exception as e:
        logging.error(f"上传图片失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# -------------------------------
# 工具 API
# -------------------------------

@app.route('/api/tools/auto-complete', methods=['POST'])
@login_required
def api_auto_complete():
    """自动补全画师名称与两个站点的链接"""
    try:
        data = request.json
        name_noob = data.get('name_noob', '')
        name_nai = data.get('name_nai', '')
        danbooru_link = data.get('danbooru_link', '')
        gelbooru_link = data.get('gelbooru_link', '')

        name_noob, name_nai, danbooru_link, gelbooru_link = auto_complete_artist(
            name_noob, name_nai, danbooru_link, gelbooru_link
        )

        return jsonify({
            "success": True,
            "data": {
                "name_noob": name_noob,
                "name_nai": name_nai,
                "danbooru_link": danbooru_link,
                "gelbooru_link": gelbooru_link,
            }
        })
    except Exception as e:
        logging.error(f"自动补全失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/tools/auto-complete-all-stream', methods=['GET'])
@login_required
def api_auto_complete_all_stream():
    """一键补全所有画师数据（SSE流式响应，带进度）"""
    def get_display_name(artist):
        """获取显示名称：优先使用NAI格式并去除artist:前缀，去除转义字符"""
        name = artist.get('name_nai') or artist.get('name_noob') or '未命名'
        # 去除 artist: 前缀
        if name.startswith('artist:'):
            name = name[7:]
        # 去除 NOOB 格式的括号转义
        name = name.replace('\\(', '(').replace('\\)', ')')
        return name

    def generate():
        try:
            source = get_data_source()
            artists = get_all_artists()
            total_artists = len(artists)
            updated_count = 0

            # 发送初始状态（带上当前数据来源，前端用于文案展示）
            yield f"data: {json.dumps({'type': 'start', 'total': total_artists, 'source': source})}\n\n"

            # 1. 补全名称和两个站点的链接
            for idx, artist in enumerate(artists):
                artist_id = artist['id']
                name_noob = artist.get('name_noob', '')
                name_nai = artist.get('name_nai', '')
                danbooru_link = artist.get('danbooru_link', '')
                gelbooru_link = artist.get('gelbooru_link', '')
                display_name = get_display_name(artist)

                new_noob, new_nai, new_danbooru, new_gelbooru = auto_complete_artist(
                    name_noob, name_nai, danbooru_link, gelbooru_link
                )

                # 检查是否有变更
                if (new_noob != name_noob or
                    new_nai != name_nai or
                    new_danbooru != danbooru_link or
                    new_gelbooru != gelbooru_link):

                    update_artist(
                        artist_id,
                        name_noob=new_noob,
                        name_nai=new_nai,
                        danbooru_link=new_danbooru,
                        gelbooru_link=new_gelbooru
                    )
                    updated_count += 1
                    # 更新内存中的对象
                    artist['name_noob'] = new_noob
                    artist['name_nai'] = new_nai
                    artist['danbooru_link'] = new_danbooru
                    artist['gelbooru_link'] = new_gelbooru

                # 发送进度 - 阶段1：名称补全
                yield f"data: {json.dumps({'type': 'progress', 'phase': 'names', 'current': idx + 1, 'total': total_artists, 'artist_name': display_name, 'updated_count': updated_count})}\n\n"

            # 2. 筛选需要获取作品数据的画师（按当前数据来源取链接）
            artists_to_fetch = []
            for artist in artists:
                if artist.get('skip_danbooru'):
                    continue

                link = artist.get('gelbooru_link') if source == SOURCE_GELBOORU else artist.get('danbooru_link')
                if not link:
                    continue

                needs_fetch = False
                if artist.get('post_count') is None or artist.get('post_count') == 0:
                    needs_fetch = True

                if not artist.get('image_example'):
                    needs_fetch = True
                else:
                    image_path = IMAGES_DIR / artist['image_example']
                    if not image_path.exists():
                        needs_fetch = True

                if needs_fetch:
                    artists_to_fetch.append({
                        'id': artist['id'],
                        'uuid': artist.get('uuid'),
                        'name_noob': artist.get('name_noob', ''),
                        'name_nai': artist.get('name_nai', ''),
                        'danbooru_link': artist.get('danbooru_link', ''),
                        'gelbooru_link': artist.get('gelbooru_link', ''),
                        'name': get_display_name(artist)
                    })

            # 发送阶段2开始信息
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'fetch', 'total': len(artists_to_fetch), 'source': source, 'message': f'开始从 {source.capitalize()} 获取 {len(artists_to_fetch)} 个画师的作品数据...'})}\n\n"

            # 3. 逐个获取作品数据（使用流式版本）
            fetched_count = 0
            image_failed_count = 0
            image_failed_artists = []

            if artists_to_fetch:
                for progress in fetch_post_counts_streaming(artists_to_fetch, source=source):
                    if progress['type'] == 'progress':
                        # 发送获取进度
                        yield f"data: {json.dumps({'type': 'progress', 'phase': 'fetch', 'current': progress['current'], 'total': progress['total'], 'artist_name': progress['artist_name']})}\n\n"
                    elif progress['type'] == 'error':
                        # 凭据/配置错误：立即反馈并结束
                        yield f"data: {json.dumps({'type': 'error', 'error': progress.get('error', '抓取失败')})}\n\n"
                        return
                    elif progress['type'] == 'result':
                        artist_id = progress['artist_id']
                        result = progress['result']
                        update_data = {}

                        if result.get('post_count') is not None:
                            update_data['post_count'] = result['post_count']
                        if result.get('example_image'):
                            update_data['image_example'] = result['example_image']
                        # 链接补全结果一并落库
                        if result.get('danbooru_link'):
                            update_data['danbooru_link'] = result['danbooru_link']
                        if result.get('gelbooru_link'):
                            update_data['gelbooru_link'] = result['gelbooru_link']

                        if update_data:
                            update_artist(artist_id, **update_data)
                            if result.get('post_count') is not None:
                                fetched_count += 1

                            if result.get('post_count') is not None and not result.get('example_image'):
                                image_failed_count += 1
                                image_failed_artists.append(progress['artist_name'])

            # 构建最终消息
            source_label = source.capitalize()
            message = f"已自动补全 {updated_count} 个画师的基本信息（数据来源：{source_label}）"
            if fetched_count > 0:
                message += f"，并成功获取了 {fetched_count} 个画师的作品数据"
            elif len(artists_to_fetch) > 0:
                message += f"，尝试获取 {len(artists_to_fetch)} 个画师的作品数据但未成功"

            if image_failed_count > 0:
                message += f"（其中 {image_failed_count} 个画师封面获取失败）"

            # 发送完成状态
            yield f"data: {json.dumps({'type': 'complete', 'message': message, 'source': source, 'updated_count': updated_count, 'fetched_count': fetched_count, 'image_failed_count': image_failed_count, 'image_failed_artists': image_failed_artists})}\n\n"

        except BooruConfigError as e:
            logging.warning(f"一键补全缺少配置: {e}")
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"
        except Exception as e:
            logging.error(f"一键补全失败: {e}")
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'Connection': 'keep-alive',
        'X-Accel-Buffering': 'no'
    })

@app.route('/api/tools/fetch-post-counts', methods=['POST'])
@login_required
def api_fetch_post_counts():
    """批量获取作品数量和示例图"""
    try:
        data = request.json
        artist_ids = data.get('artist_ids', [])

        if not artist_ids:
            return jsonify({"success": False, "error": "未指定画师ID"}), 400

        # 获取画师信息
        source = get_data_source()
        artists = []
        artist_id_to_name = {}
        for artist_id in artist_ids:
            artist = get_artist_by_id(artist_id)
            if artist:
                name = artist.get('name_noob') or artist.get('name_nai') or 'Unknown'
                artist_id_to_name[artist_id] = name
                artists.append({
                    'id': artist['id'],
                    'uuid': artist.get('uuid'),
                    'name_noob': artist.get('name_noob', ''),
                    'name_nai': artist.get('name_nai', ''),
                    'danbooru_link': artist.get('danbooru_link', ''),
                    'gelbooru_link': artist.get('gelbooru_link', ''),
                    'name': name
                })

        # 批量获取作品数量和示例图（按当前数据来源）
        results = fetch_post_counts_batch(artists, source=source)

        # 更新数据库并统计结果
        updated_count = 0
        failed_artists = []
        warnings = []

        for artist_id in artist_ids:
            if artist_id in results:
                result = results[artist_id]
                update_data = {}

                if result.get('post_count') is not None:
                    update_data['post_count'] = result['post_count']
                if result.get('example_image'):
                    update_data['image_example'] = result['example_image']
                if result.get('danbooru_link'):
                    update_data['danbooru_link'] = result['danbooru_link']
                if result.get('gelbooru_link'):
                    update_data['gelbooru_link'] = result['gelbooru_link']

                if update_data:
                    update_artist(artist_id, **update_data)
                    if result.get('post_count') is not None:
                        updated_count += 1

                    # 检查是否有警告（获取了作品数但没有图片）
                    if result.get('post_count') is not None and not result.get('example_image'):
                        artist_name = artist_id_to_name.get(artist_id, f"ID:{artist_id}")
                        warnings.append(f"{artist_name}: 获取到作品数量但未能下载示例图片")
            else:
                # 完全失败的画师
                artist_name = artist_id_to_name.get(artist_id, f"ID:{artist_id}")
                failed_artists.append(artist_name)

        # 构建响应消息
        messages = []
        if updated_count > 0:
            messages.append(f"成功获取 {updated_count} 个画师的数据（数据来源：{source.capitalize()}）")
        if warnings:
            messages.append(f"警告: {len(warnings)} 个画师未能下载图片")
        if failed_artists:
            messages.append(f"失败: {len(failed_artists)} 个画师未能获取数据")

        return jsonify({
            "success": True,
            "data": results,
            "message": "; ".join(messages),
            "source": source,
            "details": {
                "total": len(artist_ids),
                "success": updated_count,
                "warnings": warnings,
                "failed": failed_artists
            }
        })
    except BooruConfigError as e:
        logging.warning(f"抓取配置缺失: {e}")
        return jsonify({"success": False, "error": str(e)}), 400
    except BooruError as e:
        logging.error(f"抓取失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 502
    except Exception as e:
        logging.error(f"获取作品数量失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


# -------------------------------
# 导入导出 API
# -------------------------------

def _create_full_backup_zip(zip_path: Path):
    """把数据库和图片目录打包成 ZIP（数据库通过 sqlite backup 生成一致性快照）"""
    snapshot_dir = Path(tempfile.mkdtemp(prefix='monxia_export_'))
    try:
        snapshot_files = []
        for arcname, db_path in (('artists.db', DATABASE_PATH), ('config.db', CONFIG_DATABASE_PATH)):
            if not db_path.exists():
                continue
            snapshot_path = snapshot_dir / arcname
            source = sqlite3.connect(db_path)
            try:
                target = sqlite3.connect(snapshot_path)
                try:
                    source.backup(target)
                finally:
                    target.close()
            finally:
                source.close()
            snapshot_files.append((arcname, snapshot_path))

        with zipfile.ZipFile(zip_path, 'w', allowZip64=True) as zf:
            for arcname, snapshot_path in snapshot_files:
                zf.write(snapshot_path, arcname, compress_type=zipfile.ZIP_DEFLATED)

            for dir_name in IMAGE_DATA_DIRS:
                dir_path = DATA_DIR / dir_name
                # 始终写入目录项，保证空目录也能在恢复时清空旧图片
                zf.writestr(zipfile.ZipInfo(f'{dir_name}/'), b'')
                if not dir_path.is_dir():
                    continue
                for file_path in sorted(dir_path.rglob('*')):
                    if not file_path.is_file() or file_path.name.startswith('.'):
                        continue
                    arcname = f'{dir_name}/{file_path.relative_to(dir_path).as_posix()}'
                    compress_type = (
                        zipfile.ZIP_STORED
                        if file_path.suffix.lower() in ALREADY_COMPRESSED_EXTENSIONS
                        else zipfile.ZIP_DEFLATED
                    )
                    zf.write(file_path, arcname, compress_type=compress_type)
    finally:
        shutil.rmtree(snapshot_dir, ignore_errors=True)


def _validate_restored_sqlite(db_path: Path, required_tables: set):
    """校验恢复的 SQLite 文件完整性及必要数据表"""
    try:
        conn = sqlite3.connect(db_path)
        try:
            check = conn.execute('PRAGMA quick_check').fetchone()
            if not check or check[0] != 'ok':
                raise ValueError('数据包中的数据库文件已损坏')
            tables = {
                row[0]
                for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            }
        finally:
            conn.close()
    except sqlite3.DatabaseError as exc:
        raise ValueError('数据包中的数据库文件格式无效') from exc

    if not required_tables.issubset(tables):
        raise ValueError('数据包中的数据库缺少必要的数据表')


def _remove_sqlite_sidecars(db_path: Path):
    for suffix in ('-wal', '-shm', '-journal'):
        Path(f'{db_path}{suffix}').unlink(missing_ok=True)


def _restore_full_backup_zip(zip_path: Path):
    """校验并恢复完整数据包；失败时回滚到恢复前的数据"""
    restore_dir = Path(tempfile.mkdtemp(prefix='monxia_restore_', dir=str(DATA_DIR.parent)))
    backup_dir = Path(tempfile.mkdtemp(prefix='monxia_restore_backup_', dir=str(DATA_DIR.parent)))
    moves = []  # (目标路径, 备份路径或 None)
    try:
        with zipfile.ZipFile(zip_path) as zf:
            entries = []
            for info in zf.infolist():
                raw_name = info.filename.replace('\\', '/')
                if raw_name.startswith('/') or (len(raw_name) >= 2 and raw_name[1] == ':'):
                    raise ValueError('数据包包含不安全的文件路径')
                parts = [part for part in raw_name.split('/') if part not in ('', '.')]
                if any(part == '..' for part in parts):
                    raise ValueError('数据包包含不安全的文件路径')
                if not parts or parts[0] == '__MACOSX' or raw_name.endswith('.DS_Store'):
                    continue
                entries.append((info, parts, '/'.join(parts)))

            if not entries:
                raise ValueError('数据包为空')

            first_components = {parts[0] for _, parts, _ in entries}
            prefix = ''
            if 'artists.db' not in first_components:
                # 兼容把内容再包一层目录的 ZIP
                if len(first_components) != 1:
                    raise ValueError('数据包格式无效，缺少 artists.db')
                candidate = next(iter(first_components))
                if not any(
                    len(parts) > 1 and '/'.join(parts[1:]) == 'artists.db'
                    for _, parts, _ in entries
                ):
                    raise ValueError('数据包格式无效，缺少 artists.db')
                prefix = f'{candidate}/'

            rel_entries = []
            for info, _, norm_name in entries:
                if prefix and not norm_name.startswith(prefix):
                    continue
                rel = norm_name[len(prefix):]
                if not rel:
                    continue
                is_known = rel in ('artists.db', 'config.db') or any(
                    rel == dir_name or rel.startswith(f'{dir_name}/')
                    for dir_name in IMAGE_DATA_DIRS
                )
                if is_known:
                    rel_entries.append((info, rel))

            if not any(rel == 'artists.db' and not info.is_dir() for info, rel in rel_entries):
                raise ValueError('数据包格式无效，缺少 artists.db')

            restore_root = restore_dir.resolve()
            for info, rel in rel_entries:
                target = restore_dir / rel
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                if not target.resolve().is_relative_to(restore_root):
                    raise ValueError('数据包包含不安全的文件路径')
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as source, open(target, 'wb') as destination:
                    shutil.copyfileobj(source, destination)

        _validate_restored_sqlite(restore_dir / 'artists.db', {'categories', 'artists'})
        if (restore_dir / 'config.db').exists():
            _validate_restored_sqlite(restore_dir / 'config.db', {'admin_config'})

        # 恢复数据库
        db_targets = (('artists.db', DATABASE_PATH), ('config.db', CONFIG_DATABASE_PATH))
        for db_name, target in db_targets:
            new_db = restore_dir / db_name
            if not new_db.exists():
                continue
            backup = backup_dir / db_name if target.exists() else None
            if target.exists():
                shutil.move(str(target), str(backup))
            moves.append((target, backup))
            _remove_sqlite_sidecars(target)
            shutil.move(str(new_db), str(target))

        # 恢复图片目录（ZIP 中未出现的目录保持现状）
        for dir_name in IMAGE_DATA_DIRS:
            present = any(
                rel == dir_name or rel.startswith(f'{dir_name}/')
                for _, rel in rel_entries
            )
            if not present:
                continue
            target = DATA_DIR / dir_name
            backup = backup_dir / dir_name if target.exists() else None
            if target.exists():
                shutil.move(str(target), str(backup))
            moves.append((target, backup))
            new_dir = restore_dir / dir_name
            if new_dir.exists():
                shutil.move(str(new_dir), str(target))
            else:
                target.mkdir(parents=True, exist_ok=True)
    except Exception:
        # 回滚已移动的数据
        for target, backup in reversed(moves):
            try:
                if target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    target.unlink(missing_ok=True)
                    _remove_sqlite_sidecars(target)
                if backup is not None and backup.exists():
                    shutil.move(str(backup), str(target))
            except Exception:
                logging.exception(f'恢复回滚失败: {target}')
        raise
    finally:
        shutil.rmtree(restore_dir, ignore_errors=True)
        shutil.rmtree(backup_dir, ignore_errors=True)

    # 恢复后确保旧版本数据库能够补齐新字段/新表
    init_db()
    init_config_db()


@app.route('/api/export/zip', methods=['GET'])
@login_required
def api_export_zip():
    """导出完整数据包（数据库 + 图片目录）"""
    tmp_fd, tmp_name = tempfile.mkstemp(prefix='monxia_export_', suffix='.zip')
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        _create_full_backup_zip(tmp_path)
    except Exception as e:
        tmp_path.unlink(missing_ok=True)
        logging.error(f'导出完整数据包失败: {e}')
        return jsonify({"success": False, "error": str(e)}), 500

    timestamp = datetime.now().strftime('%Y%m%d_%H%M%S')
    response = send_file(
        str(tmp_path),
        mimetype='application/zip',
        as_attachment=True,
        download_name=f'monxia_full_backup_{timestamp}.zip',
        max_age=0,
    )
    response.call_on_close(lambda: tmp_path.unlink(missing_ok=True))
    return response


@app.route('/api/import/zip', methods=['POST'])
@login_required
def api_import_zip():
    """导入完整数据包（覆盖数据库与图片，导入前会校验数据包）"""
    upload = request.files.get('file')
    if not upload or not upload.filename:
        return jsonify({"success": False, "error": "未选择文件"}), 400
    if not upload.filename.lower().endswith('.zip'):
        return jsonify({"success": False, "error": "请上传 ZIP 格式的完整数据包"}), 400

    tmp_fd, tmp_name = tempfile.mkstemp(prefix='monxia_import_', suffix='.zip')
    os.close(tmp_fd)
    tmp_path = Path(tmp_name)
    try:
        upload.save(tmp_path)
        _restore_full_backup_zip(tmp_path)
    except zipfile.BadZipFile:
        return jsonify({"success": False, "error": "数据包不是有效的 ZIP 文件"}), 400
    except ValueError as e:
        return jsonify({"success": False, "error": str(e)}), 400
    except Exception as e:
        logging.error(f'导入完整数据包失败: {e}')
        return jsonify({"success": False, "error": str(e)}), 500
    finally:
        tmp_path.unlink(missing_ok=True)

    try:
        artist_count = len(get_all_artists())
        category_count = len(get_all_categories())
        preset_count = len(get_all_presets())
        message = (
            f'完整数据导入成功：{category_count} 个分类、{artist_count} 个画师、'
            f'{preset_count} 个画师串，账号、配置与图片已一并恢复'
        )
    except Exception:
        message = '完整数据导入成功'

    return jsonify({"success": True, "message": message})


@app.route('/api/export/json', methods=['GET'])
@login_required
def api_export_json():
    """导出为 JSON（画师串仅名称 / 格式 / 内容，不包含参考图）"""
    try:
        categories = get_all_categories()
        artists = get_all_artists()
        presets = [
            {
                "name": preset["name"],
                "format": preset["format"],
                "text": preset["text"],
            }
            for preset in get_all_presets()
        ]

        data = {
            "version": 2,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "categories": categories,
            "artists": artists,
            "presets": presets,
        }

        return jsonify({"success": True, "data": data})
    except Exception as e:
        logging.error(f"导出JSON失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/import/json-stream', methods=['POST'])
@login_required
def api_import_json_stream():
    """
    异步并发导入JSON数据（SSE流式响应，带进度）
    使用并发处理提高导入效率
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed
    import threading

    # 获取请求数据
    data = request.get_json(silent=True) or {}
    if not isinstance(data, dict):
        data = {}
    categories_data = data.get('categories', [])
    artists_data = data.get('artists', [])
    presets_data = data.get('presets', [])
    if not isinstance(presets_data, list):
        presets_data = []

    def generate():
        try:
            total_artists = len(artists_data)
            total_categories = len(categories_data)
            total_presets = len(presets_data)

            # 发送初始状态
            yield f"data: {json.dumps({'type': 'start', 'total_categories': total_categories, 'total_artists': total_artists, 'total_presets': total_presets})}\n\n"

            # ========== 阶段1：处理分类 ==========
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'categories', 'message': '正在处理分类...'})}\n\n"

            category_map = {}  # 旧ID -> 新ID
            existing_categories = {c['name']: c['id'] for c in get_all_categories()}

            for idx, cat in enumerate(categories_data):
                old_id = cat.get('id')
                cat_name = cat['name']

                if cat_name in existing_categories:
                    new_id = existing_categories[cat_name]
                else:
                    new_id = create_category(cat_name)
                    existing_categories[cat_name] = new_id

                category_map[old_id] = new_id

                # 每处理10个分类发送一次进度
                if (idx + 1) % 10 == 0 or idx == total_categories - 1:
                    yield f"data: {json.dumps({'type': 'progress', 'phase': 'categories', 'current': idx + 1, 'total': total_categories})}\n\n"

            yield f"data: {json.dumps({'type': 'phase_complete', 'phase': 'categories', 'count': len(categories_data)})}\n\n"

            # ========== 阶段2：预加载现有画师数据用于去重 ==========
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'dedup_load', 'message': '正在加载现有数据...'})}\n\n"

            existing_artists = get_all_artists_for_dedup()
            uncategorized = next((c for c in get_all_categories() if c['name'] == '未分类'), None)
            uncategorized_id = uncategorized['id'] if uncategorized else None

            yield f"data: {json.dumps({'type': 'phase_complete', 'phase': 'dedup_load', 'message': '数据加载完成'})}\n\n"

            # ========== 阶段3：并发处理画师数据 ==========
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'process', 'message': '正在处理画师数据...'})}\n\n"

            # 用于收集处理结果
            to_create = []
            to_update = []
            processed_count = 0
            lock = threading.Lock()

            def process_artist(artist_item):
                """处理单个画师数据，返回处理结果"""
                nonlocal processed_count

                # 处理分类映射
                category_ids = []

                if 'categories' in artist_item:
                    for cat in artist_item['categories']:
                        old_cat_id = cat.get('id')
                        if old_cat_id in category_map:
                            category_ids.append(category_map[old_cat_id])
                elif 'category_id' in artist_item:
                    old_category_id = artist_item.get('category_id')
                    new_category_id = category_map.get(old_category_id)
                    if new_category_id:
                        category_ids = [new_category_id]

                if not category_ids and uncategorized_id:
                    category_ids = [uncategorized_id]

                if not category_ids:
                    return None

                name_noob = artist_item.get('name_noob', '').strip()
                name_nai = artist_item.get('name_nai', '').strip()
                danbooru_link = artist_item.get('danbooru_link', '').strip()
                gelbooru_link = artist_item.get('gelbooru_link', '').strip()
                # 导入时双向补全两个站点的链接（旧导出文件只有 Danbooru 链接）
                danbooru_link, gelbooru_link = sync_links(name_noob, name_nai, danbooru_link, gelbooru_link)

                # 快速去重检查（使用预加载的数据）
                existing_artist = None
                if name_noob and name_noob in existing_artists['by_noob']:
                    existing_artist = existing_artists['by_noob'][name_noob]
                elif name_nai and name_nai in existing_artists['by_nai']:
                    existing_artist = existing_artists['by_nai'][name_nai]
                elif danbooru_link and danbooru_link in existing_artists['by_link']:
                    existing_artist = existing_artists['by_link'][danbooru_link]

                result = {
                    'category_ids': category_ids,
                    'name_noob': name_noob,
                    'name_nai': name_nai,
                    'danbooru_link': danbooru_link,
                    'gelbooru_link': gelbooru_link,
                    'post_count': artist_item.get('post_count'),
                    'notes': artist_item.get('notes', ''),
                    'skip_danbooru': artist_item.get('skip_danbooru', False)
                }

                if existing_artist:
                    result['id'] = existing_artist['id']
                    result['action'] = 'update'
                else:
                    result['image_example'] = ''  # 新导入的画师清空图片
                    result['action'] = 'create'

                with lock:
                    processed_count += 1

                return result

            # 使用线程池并发处理
            batch_size = 100
            max_workers = min(8, (total_artists // 100) + 1)  # 动态调整线程数

            with ThreadPoolExecutor(max_workers=max_workers) as executor:
                futures = {executor.submit(process_artist, artist): i for i, artist in enumerate(artists_data)}

                for future in as_completed(futures):
                    result = future.result()
                    if result:
                        if result['action'] == 'create':
                            to_create.append(result)
                        else:
                            to_update.append(result)

                    # 每处理50个发送一次进度
                    current = len(to_create) + len(to_update)
                    if current % 50 == 0 or current == total_artists:
                        yield f"data: {json.dumps({'type': 'progress', 'phase': 'process', 'current': current, 'total': total_artists})}\n\n"

            yield f"data: {json.dumps({'type': 'phase_complete', 'phase': 'process', 'to_create': len(to_create), 'to_update': len(to_update)})}\n\n"

            # ========== 阶段4：批量写入数据库 ==========
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'database', 'message': '正在写入数据库...'})}\n\n"

            # 批量创建
            created_count = 0
            if to_create:
                # 分批创建，每批100个
                for i in range(0, len(to_create), batch_size):
                    batch = to_create[i:i + batch_size]
                    batch_create_artists(batch)
                    created_count += len(batch)
                    yield f"data: {json.dumps({'type': 'progress', 'phase': 'database', 'action': 'create', 'current': created_count, 'total': len(to_create)})}\n\n"

            # 批量更新
            updated_count = 0
            if to_update:
                for i in range(0, len(to_update), batch_size):
                    batch = to_update[i:i + batch_size]
                    batch_update_artists(batch)
                    updated_count += len(batch)
                    yield f"data: {json.dumps({'type': 'progress', 'phase': 'database', 'action': 'update', 'current': updated_count, 'total': len(to_update)})}\n\n"

            yield f"data: {json.dumps({'type': 'phase_complete', 'phase': 'database', 'created': created_count, 'updated': updated_count})}\n\n"

            # ========== 阶段5：处理画师串（仅名称 / 格式 / 内容，不包含参考图） ==========
            yield f"data: {json.dumps({'type': 'phase', 'phase': 'presets', 'message': '正在处理画师串...'})}\n\n"

            presets_created = 0
            presets_updated = 0
            presets_skipped = 0

            for idx, item in enumerate(presets_data):
                if not isinstance(item, dict):
                    presets_skipped += 1
                    continue

                name = str(item.get('name', '')).strip()
                text = str(item.get('text', '')).strip()
                format_value = str(item.get('format', '')).strip().lower()
                if format_value not in ('noob', 'nai'):
                    format_value = 'noob'

                if not name or not text:
                    presets_skipped += 1
                    continue

                try:
                    action, _ = upsert_preset_by_name(name, format_value, text)
                    if action == 'created':
                        presets_created += 1
                    else:
                        presets_updated += 1
                except Exception as e:
                    logging.warning(f"导入画师串失败 {name}: {e}")
                    presets_skipped += 1

                if total_presets > 0 and ((idx + 1) % 20 == 0 or idx == total_presets - 1):
                    yield f"data: {json.dumps({'type': 'progress', 'phase': 'presets', 'current': idx + 1, 'total': total_presets})}\n\n"

            yield f"data: {json.dumps({'type': 'phase_complete', 'phase': 'presets', 'created': presets_created, 'updated': presets_updated, 'skipped': presets_skipped})}\n\n"

            # 发送完成状态
            message = (
                f"成功导入 {len(categories_data)} 个分类，新增 {created_count} 个画师，"
                f"更新 {updated_count} 个画师，新增 {presets_created} 个画师串，"
                f"更新 {presets_updated} 个画师串"
            )
            yield f"data: {json.dumps({'type': 'complete', 'message': message, 'categories_count': len(categories_data), 'created_count': created_count, 'updated_count': updated_count, 'presets_created': presets_created, 'presets_updated': presets_updated})}\n\n"

        except Exception as e:
            logging.error(f"导入JSON失败: {e}")
            yield f"data: {json.dumps({'type': 'error', 'error': str(e)})}\n\n"

    return Response(generate(), mimetype='text/event-stream', headers={
        'Cache-Control': 'no-cache',
        'Connection': 'keep-alive',
        'X-Accel-Buffering': 'no'
    })


# -------------------------------
# 画师串(预设)管理 API
# -------------------------------

MAX_PRESET_IMAGES = 5
MAX_PRESET_IMAGE_BYTES = 15 * 1024 * 1024


def _parse_preset_payload():
    """读取并校验画师串请求体"""
    data = request.get_json(silent=True) or {}
    name = str(data.get('name', '')).strip()
    description = str(data.get('description', '')).strip()
    format_value = str(data.get('format', '')).strip().lower()
    text = str(data.get('text', '')).strip()

    if not name:
        return None, "名称不能为空"
    if len(name) > 100:
        return None, "名称不能超过 100 个字符"
    if len(description) > 500:
        return None, "描述不能超过 500 个字符"
    if format_value not in ('noob', 'nai'):
        return None, "格式必须是 noob 或 nai"
    if not text:
        return None, "画师串内容不能为空"
    if len(text) > 20000:
        return None, "画师串内容过长"

    return {
        'name': name,
        'description': description,
        'format': format_value,
        'text': text,
    }, None


def _save_preset_image(file, preset_id: int):
    """压缩并保存单张画师串参考图，返回 (filename, error)"""
    if not file or not file.filename:
        return None, '未选择文件'
    if not allowed_file(file.filename):
        return None, '不支持的文件格式'

    try:
        content = file.read()
        if len(content) > MAX_PRESET_IMAGE_BYTES:
            return None, '图片超过 15MB'

        with Image.open(BytesIO(content)) as image:
            image = ImageOps.exif_transpose(image)
            if image.mode != 'RGB':
                image = image.convert('RGB')
            image.thumbnail((2048, 2048), Image.LANCZOS)
            filename = f"{preset_id}_{uuid.uuid4().hex}.jpg"
            image.save(PRESET_IMAGES_DIR / filename, 'JPEG', quality=82, optimize=True)
            return filename, None
    except Exception as e:
        logging.warning(f"画师串参考图处理失败: {e}")
        return None, '无效的图片文件'


@app.route('/api/presets', methods=['GET'])
@login_required
def api_get_presets():
    """获取所有画师串（含参考图列表）"""
    try:
        return jsonify({"success": True, "data": get_all_presets()})
    except Exception as e:
        logging.error(f"获取画师串失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/presets', methods=['POST'])
@login_required
def api_create_preset():
    """创建画师串（只保存一种格式）"""
    payload, error = _parse_preset_payload()
    if error:
        return jsonify({"success": False, "error": error}), 400

    try:
        preset = create_preset(
            payload['name'], payload['description'], payload['format'], payload['text']
        )
        return jsonify({"success": True, "data": preset})
    except sqlite3.IntegrityError:
        return jsonify({"success": False, "error": "画师串名称已存在"}), 409
    except Exception as e:
        logging.error(f"创建画师串失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/presets/<int:preset_id>', methods=['PUT'])
@login_required
def api_update_preset(preset_id):
    """更新画师串"""
    payload, error = _parse_preset_payload()
    if error:
        return jsonify({"success": False, "error": error}), 400

    try:
        updated = update_preset_record(
            preset_id,
            payload['name'],
            payload['description'],
            payload['format'],
            payload['text'],
        )
        if not updated:
            return jsonify({"success": False, "error": "画师串不存在"}), 404

        return jsonify({"success": True, "data": get_preset_by_id(preset_id)})
    except sqlite3.IntegrityError:
        return jsonify({"success": False, "error": "画师串名称已存在"}), 409
    except Exception as e:
        logging.error(f"更新画师串失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/presets/<int:preset_id>', methods=['DELETE'])
@login_required
def api_delete_preset(preset_id):
    """删除画师串、图片记录与图片文件"""
    try:
        filenames = delete_preset_record(preset_id)
        if filenames is None:
            return jsonify({"success": False, "error": "画师串不存在"}), 404

        for filename in filenames:
            path = PRESET_IMAGES_DIR / filename
            if path.exists():
                try:
                    path.unlink()
                except OSError as e:
                    logging.warning(f"删除画师串参考图失败 {filename}: {e}")

        return jsonify({"success": True})
    except Exception as e:
        logging.error(f"删除画师串失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/presets/<int:preset_id>/images', methods=['POST'])
@login_required
def api_upload_preset_images(preset_id):
    """批量上传画师串参考图（最多 5 张）"""
    try:
        if not get_preset_by_id(preset_id):
            return jsonify({"success": False, "error": "画师串不存在"}), 404

        files = request.files.getlist('files')
        if not files:
            single = request.files.get('file')
            files = [single] if single else []

        if not files:
            return jsonify({"success": False, "error": "未上传文件"}), 400

        current_count = count_preset_images(preset_id)
        if current_count + len(files) > MAX_PRESET_IMAGES:
            return jsonify({
                "success": False,
                "error": f"参考图最多 {MAX_PRESET_IMAGES} 张",
            }), 400

        created = []
        failed = []
        for file in files:
            filename, error = _save_preset_image(file, preset_id)
            if not filename:
                failed.append({"name": file.filename or '未命名', "error": error or '上传失败'})
                continue
            try:
                created.append(add_preset_image(preset_id, filename))
            except Exception as e:
                path = PRESET_IMAGES_DIR / filename
                if path.exists():
                    path.unlink()
                failed.append({"name": file.filename or '未命名', "error": str(e)})

        if not created and failed:
            return jsonify({
                "success": False,
                "error": failed[0]['error'],
                "data": {"images": [], "failed": failed},
            }), 400

        return jsonify({
            "success": True,
            "data": {"images": created, "failed": failed},
        })
    except Exception as e:
        logging.error(f"上传画师串参考图失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500


@app.route('/api/presets/<int:preset_id>/images/<int:image_id>', methods=['DELETE'])
@login_required
def api_delete_preset_image(preset_id, image_id):
    """删除单张画师串参考图"""
    try:
        filename = delete_preset_image(preset_id, image_id)
        if not filename:
            return jsonify({"success": False, "error": "参考图不存在"}), 404

        path = PRESET_IMAGES_DIR / filename
        if path.exists():
            try:
                path.unlink()
            except OSError as e:
                logging.warning(f"删除画师串参考图失败 {filename}: {e}")

        return jsonify({"success": True})
    except Exception as e:
        logging.error(f"删除画师串参考图失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

# -------------------------------
# 登录背景图 API
# -------------------------------

@app.route('/api/background', methods=['GET'])
def api_get_background():
    """获取当前登录背景图信息（不需要登录）"""
    try:
        # 检查是否有自定义背景图
        custom_bg = BACKGROUNDS_DIR / 'login_bg.jpg'
        if custom_bg.exists():
            return jsonify({
                "success": True,
                "data": {
                    "has_custom": True,
                    "url": "/backgrounds/login_bg.jpg"
                }
            })
        else:
            return jsonify({
                "success": True,
                "data": {
                    "has_custom": False,
                    "url": None
                }
            })
    except Exception as e:
        logging.error(f"获取背景图失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/background/upload', methods=['POST'])
@login_required
def api_upload_background():
    """上传登录背景图"""
    try:
        if 'file' not in request.files:
            return jsonify({"success": False, "error": "未上传文件"}), 400

        file = request.files['file']
        if file.filename == '':
            return jsonify({"success": False, "error": "未选择文件"}), 400

        if not allowed_file(file.filename):
            return jsonify({"success": False, "error": "不支持的文件格式"}), 400

        # 删除旧的背景图（如果存在）
        old_bg = BACKGROUNDS_DIR / 'login_bg.jpg'
        if old_bg.exists():
            old_bg.unlink()
            logging.info("删除旧背景图")

        # 使用 Pillow 处理图片并保存为 JPEG
        try:
            file_content = file.read()
            with Image.open(BytesIO(file_content)) as img:
                # 转换为 RGB 模式
                if img.mode in ('RGBA', 'P', 'LA'):
                    img = img.convert('RGB')

                # 保存为 JPEG，质量 85%
                filepath = BACKGROUNDS_DIR / 'login_bg.jpg'
                img.save(filepath, 'JPEG', quality=85, optimize=True)
                logging.info("上传并保存背景图: login_bg.jpg")
        except Exception as e:
            logging.error(f"背景图处理失败: {e}")
            return jsonify({"success": False, "error": "无效的图片文件"}), 400

        return jsonify({
            "success": True,
            "data": {
                "url": "/backgrounds/login_bg.jpg"
            },
            "message": "背景图上传成功"
        })

    except Exception as e:
        logging.error(f"上传背景图失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

@app.route('/api/background', methods=['DELETE'])
@login_required
def api_delete_background():
    """删除自定义背景图，恢复默认"""
    try:
        custom_bg = BACKGROUNDS_DIR / 'login_bg.jpg'
        if custom_bg.exists():
            custom_bg.unlink()
            logging.info("删除自定义背景图")
            return jsonify({"success": True, "message": "已恢复默认背景"})
        else:
            return jsonify({"success": True, "message": "当前已是默认背景"})
    except Exception as e:
        logging.error(f"删除背景图失败: {e}")
        return jsonify({"success": False, "error": str(e)}), 500

# -------------------------------
# 健康检查
# -------------------------------

@app.route('/api/health', methods=['GET'])
def api_health():
    """健康检查接口"""
    return jsonify({"success": True, "message": "API is running"})

# -------------------------------
# 前端静态文件服务
# -------------------------------

@app.route('/', defaults={'path': ''})
@app.route('/<path:path>')
def serve_frontend(path):
    """
    提供前端静态文件服务
    - 如果请求的是静态文件（存在于 dist 目录），直接返回
    - 否则返回 index.html（支持 SPA 前端路由）
    """
    # 排除 API 路由、图片和背景图
    if path.startswith('api/') or path.startswith('images/') or path.startswith('backgrounds/'):
        return jsonify({"success": False, "error": "Not found"}), 404

    # 检查文件是否存在
    file_path = FRONTEND_DIST_DIR / path
    if path and file_path.exists() and file_path.is_file():
        return send_from_directory(FRONTEND_DIST_DIR, path)

    # 返回 index.html（SPA 路由支持）
    index_path = FRONTEND_DIST_DIR / 'index.html'
    if index_path.exists():
        return send_from_directory(FRONTEND_DIST_DIR, 'index.html')
    else:
        return jsonify({
            "success": False,
            "error": "前端文件未找到，请先构建前端: cd frontend && npm run build"
        }), 404

if __name__ == '__main__':
    app.run(debug=True, host='0.0.0.0', port=5000)
