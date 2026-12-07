"""An inline-svg header logo rendered at onboarding (core/company_logo_render.py,
the backfill's `logo` step and `render_company_logo_task`; 2026-12-07). No
browser: the render is mocked; the image handling is real."""
import io
import os
import tempfile
from unittest import mock

from django.test import TestCase, override_settings

from core import company_logo_render as clr
from core.models import Company


def png(color, size=(40, 20)):
    from PIL import Image
    im = Image.new('RGBA', size, color)
    buf = io.BytesIO()
    im.save(buf, 'PNG')
    return buf.getvalue()


class ImageTests(TestCase):
    def test_a_white_logo_is_set_on_slate_and_a_dark_one_is_left(self):
        from PIL import Image
        white = Image.open(io.BytesIO(clr.on_dark_if_white(png((255, 255, 255, 255)))))
        self.assertEqual(white.size, (40 + 24, 20 + 24))
        self.assertEqual(white.getpixel((0, 0))[:3], clr.SLATE)
        dark = png((10, 60, 120, 255))
        self.assertEqual(clr.on_dark_if_white(dark), dark)
        clear = png((255, 255, 255, 0))
        self.assertEqual(clr.on_dark_if_white(clear), clear)

    def test_a_logo_is_wider_than_an_icon_and_smaller_than_a_hero(self):
        self.assertTrue(clr.logo_sized({'width': 180, 'height': 48}))
        self.assertFalse(clr.logo_sized({'width': 24, 'height': 24}))        # an icon
        self.assertFalse(clr.logo_sized({'width': 1400, 'height': 600}))     # a hero drawing
        self.assertFalse(clr.logo_sized(None))


class StepTests(TestCase):
    def setUp(self):
        self.c = Company.objects.create(name='Svg Gold Corp.', website='https://svggold.test/')

    def test_the_step_queues_the_render_only_when_there_is_no_logo(self):
        from core import tasks_onboarding as to
        with mock.patch.object(to.render_company_logo_task, 'apply_async', return_value=mock.Mock(id='t1')) as q:
            self.assertEqual(to.step_logo(self.c), 'queued on scrape (t1)')
            self.c.logo_url = 'https://svggold.test/logo.png'
            self.assertEqual(to.step_logo(self.c), 'skipped: a logo is on file')
            self.c.logo_url, self.c.website = '', ''
            self.assertEqual(to.step_logo(self.c), 'skipped: no website')
        self.assertEqual(q.call_count, 1)
        self.assertIn('logo', to.STEPS)

    def test_the_render_stores_the_png_and_names_it(self):
        from core.tasks_onboarding import render_company_logo_task
        with tempfile.TemporaryDirectory() as media, \
                override_settings(MEDIA_ROOT=media, SITE_URL='https://jmi.example'), \
                mock.patch.object(clr, 'render_header_svg', return_value=('header svg', png((255, 255, 255, 255)))):
            out = render_company_logo_task(self.c.id)
            self.assertTrue(os.path.exists(os.path.join(media, 'logos', f'c{self.c.id}.png')))
        self.c.refresh_from_db()
        self.assertEqual(self.c.logo_url, f'https://jmi.example/media/logos/c{self.c.id}.png')
        self.assertIn('rendered from header svg', out)

    def test_nothing_found_or_a_failure_leaves_the_initials(self):
        from core.tasks_onboarding import render_company_logo_task
        with mock.patch.object(clr, 'render_header_svg', return_value=(None, None)):
            self.assertEqual(render_company_logo_task(self.c.id), 'skipped: no inline svg logo in the header')
        with mock.patch.object(clr, 'render_header_svg', side_effect=RuntimeError('net::ERR_NAME_NOT_RESOLVED')):
            self.assertEqual(render_company_logo_task(self.c.id), 'failed: RuntimeError')
        self.c.refresh_from_db()
        self.assertEqual(self.c.logo_url, '')
        self.assertEqual(render_company_logo_task(999999), 'skipped: no such company')
