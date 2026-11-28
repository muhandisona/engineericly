import hmac
import json
import math
import os

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import URLValidator
from django.http import JsonResponse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.csrf import csrf_exempt

from .models import PostLink, PublishState
from .publisher import request_publish_now

ALLOWED_IMAGE_EXTENSIONS = {'jpg', 'jpeg', 'png', 'webp', 'gif'}
MAX_IMAGE_SIZE_BYTES = 15 * 1024 * 1024
BOOL_FIELDS = (
    'show_for_instagram',
    'show_for_tiktok',
    'show_for_youtube',
    'is_pinned',
)
_HTTP_URL_VALIDATOR = URLValidator(schemes=['http', 'https'])


def _error(message, status=400):
    return JsonResponse({'error': message}, status=status)


def _authorize(request):
    expected = getattr(settings, 'AGENT_API_TOKEN', '') or ''
    if not expected:
        return _error('agent API is disabled', status=503)

    auth_header = request.META.get('HTTP_AUTHORIZATION', '')
    parts = auth_header.split(None, 1)
    if len(parts) != 2 or parts[0].lower() != 'bearer':
        return _error('Unauthorized', status=401)

    if not hmac.compare_digest(parts[1].encode('utf-8'), expected.encode('utf-8')):
        return _error('Unauthorized', status=401)

    return None


def serialize_post(request, post, now=None):
    """Turn a PostLink into the agent API JSON shape."""
    if now is None:
        now = timezone.now()
    return {
        'id': post.id,
        'title': post.title,
        'link': post.link,
        'show_for_instagram': bool(post.show_for_instagram),
        'show_for_tiktok': bool(post.show_for_tiktok),
        'show_for_youtube': bool(post.show_for_youtube),
        'is_pinned': bool(post.is_pinned),
        'order': post.order,
        'published_at': post.published_at.isoformat() if post.published_at else None,
        'created_at': post.created_at.isoformat() if post.created_at else None,
        'updated_at': post.updated_at.isoformat() if post.updated_at else None,
        'image_url': request.build_absolute_uri(post.file.url) if post.file else '',
        'live': bool(post.published_at is None or post.published_at <= now),
    }


def serialize_publish_state(state):
    """Turn PublishState into the agent API JSON shape."""
    return {
        'needs_publish': state.needs_publish,
        'changed_at': state.changed_at.isoformat() if state.changed_at else None,
        'last_published_at': state.last_published_at.isoformat() if state.last_published_at else None,
        'last_status': state.last_status,
        'last_error': (state.last_error or '')[:500],
        'last_url': state.last_url,
        'public_site_url': settings.PUBLIC_SITE_URL,
    }


def _parse_title(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('title is required')
    cleaned = value.strip()
    if len(cleaned) > 255:
        raise ValueError('title must be 255 characters or fewer')
    return cleaned


def _parse_link(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('link is required')
    cleaned = value.strip()
    try:
        _HTTP_URL_VALIDATOR(cleaned)
    except ValidationError as exc:
        raise ValueError('link must be a valid http(s) URL') from exc
    if len(cleaned) > 200:
        raise ValueError('link must be 200 characters or fewer')
    return cleaned


def _parse_bool(value, field_name):
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ('true', '1'):
            return True
        if norm in ('false', '0'):
            return False
    raise ValueError(f"{field_name} must be 'true', 'false', '1', or '0'")


def _parse_order(value):
    if value is None or value == '':
        return None
    if isinstance(value, bool):
        raise ValueError('order must be a number')
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError('order must be a number') from exc
    if not math.isfinite(num):
        raise ValueError('order must be a finite number')
    return num


def _parse_published_at(value):
    if value is None or value == '':
        return None
    if not isinstance(value, str):
        raise ValueError('published_at must be an ISO 8601 datetime string')
    dt = parse_datetime(value.strip())
    if dt is None:
        raise ValueError('published_at must be a valid ISO 8601 datetime')
    if timezone.is_naive(dt):
        dt = timezone.make_aware(dt, timezone.get_default_timezone())
    return dt


def _validate_image(uploaded):
    if uploaded is None:
        raise ValueError('image is required')
    ext = os.path.splitext(uploaded.name or '')[1].lower().lstrip('.')
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise ValueError('image extension must be one of jpg, jpeg, png, webp, gif')
    if uploaded.size > MAX_IMAGE_SIZE_BYTES:
        raise ValueError('image must be 15 MB or smaller')
    return uploaded


def _apply_post_fields(post, data, require_required=False, image_file=None, require_image=False):
    if require_required or 'title' in data:
        if 'title' not in data:
            raise ValueError('title is required')
        post.title = _parse_title(data['title'])

    if require_required or 'link' in data:
        if 'link' not in data:
            raise ValueError('link is required')
        post.link = _parse_link(data['link'])

    for field in BOOL_FIELDS:
        if field in data:
            setattr(post, field, _parse_bool(data[field], field))

    if 'order' in data:
        post.order = _parse_order(data['order'])

    if 'published_at' in data:
        post.published_at = _parse_published_at(data['published_at'])

    validated_image = None
    if require_image or image_file is not None:
        validated_image = _validate_image(image_file)

    return validated_image


@csrf_exempt
def posts_collection(request):
    auth_error = _authorize(request)
    if auth_error is not None:
        return auth_error

    if request.method == 'GET':
        now = timezone.now()
        items = [serialize_post(request, p, now=now) for p in PostLink.objects.all()]
        return JsonResponse({'items': items, 'count': len(items)})

    if request.method == 'POST':
        post = PostLink()
        try:
            image_file = _apply_post_fields(
                post,
                request.POST,
                require_required=True,
                image_file=request.FILES.get('image'),
                require_image=True,
            )
        except ValueError as exc:
            return _error(str(exc), status=400)

        post.file = image_file
        post.save()
        return JsonResponse(serialize_post(request, post), status=201)

    return _error('Method not allowed', status=405)


@csrf_exempt
def post_detail(request, post_id):
    auth_error = _authorize(request)
    if auth_error is not None:
        return auth_error

    post = PostLink.objects.filter(pk=post_id).first()
    if post is None:
        return _error('Post not found', status=404)

    if request.method == 'GET':
        return JsonResponse(serialize_post(request, post))

    if request.method == 'POST':
        old_storage = post.file.storage if post.file else None
        old_name = post.file.name if post.file else ''
        try:
            new_image = _apply_post_fields(
                post,
                request.POST,
                image_file=request.FILES.get('image'),
            )
        except ValueError as exc:
            return _error(str(exc), status=400)

        if new_image is not None:
            post.file = new_image
        post.save()
        if new_image is not None and old_name and old_name != post.file.name and old_storage:
            old_storage.delete(old_name)
        return JsonResponse(serialize_post(request, post))

    if request.method == 'PATCH':
        try:
            payload = json.loads(request.body.decode('utf-8') if request.body else '{}')
        except (UnicodeDecodeError, json.JSONDecodeError):
            return _error('Invalid JSON body', status=400)
        if not isinstance(payload, dict):
            return _error('JSON body must be an object', status=400)
        if 'image' in payload and payload['image'] is not None:
            return _error('image must be uploaded via multipart POST', status=400)

        try:
            _apply_post_fields(post, payload)
        except ValueError as exc:
            return _error(str(exc), status=400)

        post.save()
        return JsonResponse(serialize_post(request, post))

    if request.method == 'DELETE':
        storage = post.file.storage if post.file else None
        file_name = post.file.name if post.file else ''
        post.delete()
        if file_name and storage:
            storage.delete(file_name)
        return JsonResponse({'deleted': post_id})

    return _error('Method not allowed', status=405)


@csrf_exempt
def publish_view(request):
    auth_error = _authorize(request)
    if auth_error is not None:
        return auth_error

    if request.method == 'GET':
        return JsonResponse(serialize_publish_state(PublishState.get()))

    if request.method == 'POST':
        state = request_publish_now()
        return JsonResponse(serialize_publish_state(state), status=202)

    return _error('Method not allowed', status=405)
