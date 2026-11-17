from datetime import timedelta

from django.contrib.auth.models import Permission, User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import ImplEvents, Schedule, Staff, Store


@override_settings(SECURE_SSL_REDIRECT=False, ALLOWED_HOSTS=['testserver'])
class PositionSelectTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.today = timezone.localdate()
        cls.past = cls.today - timedelta(days=7)
        cls.boss = User.objects.create_superuser('roles-boss', password='test-password')
        cls.user = User.objects.create_user('roles-staff')
        cls.user.user_permissions.add(Permission.objects.get(content_type__app_label='tph_system', codename='add_sales'))
        cls.staff = Staff.objects.create(f_name='Тестов', name='Иван', date_empl=cls.past, st_username=cls.user)
        cls.other = Staff.objects.create(f_name='Другой', name='Пётр', date_empl=cls.past)
        cls.store = Store.objects.create(name='Первая точка', short_name='test-one')
        cls.other_store = Store.objects.create(name='Вторая точка', short_name='test-two')
        cls.current = Schedule.objects.create(staff=cls.staff, store=cls.store, date=cls.today)
        cls.historic = Schedule.objects.create(staff=cls.staff, store=cls.store, date=cls.past)
        cls.other_current = Schedule.objects.create(staff=cls.other, store=cls.other_store, date=cls.today)
        cls.other_historic = Schedule.objects.create(staff=cls.other, store=cls.other_store, date=cls.past)

    def setUp(self):
        self.url = reverse('position_select')

    def payload(self, shift, position='Фотограф'):
        return {
            'form-TOTAL_FORMS': '1', 'form-INITIAL_FORMS': '1',
            'form-MIN_NUM_FORMS': '0', 'form-MAX_NUM_FORMS': '1000',
            'form-0-id': str(shift.pk), 'form-0-position': position,
        }

    def test_all_stores_permission_allows_date_picker_and_historic_shifts(self):
        self.client.force_login(self.boss)
        response = self.client.get(self.url, {'selected_date': self.past.strftime('%d.%m.%Y')})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['date'], self.past)
        self.assertContains(response, 'id="date-filter-form"')
        self.assertContains(response, '<title>Роли сотрудников</title>', html=True)
        self.assertIn(self.historic, response.context['formset'].queryset)
        self.assertIn(self.other_historic, response.context['formset'].queryset)
        self.assertNotIn(self.current, response.context['formset'].queryset)

    def test_ordinary_user_cannot_select_date_or_see_other_stores(self):
        self.client.force_login(self.user)
        response = self.client.get(self.url, {'selected_date': self.past.isoformat()})
        self.assertEqual(response.context['date'], self.today)
        self.assertNotContains(response, 'id="date-filter-form"')
        self.assertEqual(list(response.context['formset'].queryset), [self.current])

    def test_historic_post_changes_only_selected_shift_and_logs_event(self):
        self.client.force_login(self.boss)
        response = self.client.post(f'{self.url}?selected_date={self.past.isoformat()}', self.payload(self.historic))
        self.assertRedirects(response, reverse('sales'), fetch_redirect_response=False)
        self.historic.refresh_from_db()
        self.current.refresh_from_db()
        self.assertEqual(self.historic.position, 'Фотограф')
        self.assertEqual(self.current.position, 'Роль не указана')
        self.assertTrue(ImplEvents.objects.filter(event_type='Position_Select', status='Успешно').exists())

    def test_forged_id_for_another_date_is_rejected(self):
        self.client.force_login(self.boss)
        response = self.client.post(f'{self.url}?selected_date={self.past.isoformat()}', self.payload(self.current))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['formset'].errors)
        self.current.refresh_from_db()
        self.assertEqual(self.current.position, 'Роль не указана')

    def test_ordinary_user_cannot_post_historic_or_other_store_ids(self):
        self.client.force_login(self.user)
        for shift in [self.historic, self.other_current]:
            with self.subTest(shift=shift.pk):
                response = self.client.post(f'{self.url}?selected_date={self.past.isoformat()}', self.payload(shift))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.context['formset'].errors)
                shift.refresh_from_db()
                self.assertEqual(shift.position, 'Роль не указана')

    def test_invalid_date_does_not_save_today(self):
        self.client.force_login(self.boss)
        response = self.client.post(f'{self.url}?selected_date=wrong-date', self.payload(self.current))
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context['date_filter'].form.errors)
        self.current.refresh_from_db()
        self.assertEqual(self.current.position, 'Роль не указана')

    def test_form_error_preserves_selected_date(self):
        self.client.force_login(self.boss)
        response = self.client.post(f'{self.url}?selected_date={self.past.isoformat()}', self.payload(self.historic, 'Недопустимая роль'))
        self.assertEqual(response.context['date'], self.past)
        self.assertTrue(response.context['formset'].errors)
        self.assertContains(response, f'selected_date={self.past.isoformat()}')

    def test_future_date_without_shifts_has_empty_message(self):
        self.client.force_login(self.boss)
        response = self.client.get(self.url, {'selected_date': (self.today + timedelta(days=7)).isoformat()})
        self.assertContains(response, 'На выбранную дату доступных смен нет.')
        self.assertNotContains(response, 'type="submit">Сохранить')

    def test_sales_permission_is_still_required(self):
        user = User.objects.create_user('no-sales-permission')
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.url).status_code, 403)
