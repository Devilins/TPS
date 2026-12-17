from django.db import migrations, models
from django.db.models import F, Q
import hashlib
import json


def preserve_manual_choices(apps, schema_editor):
    assignment = apps.get_model('schauto', 'Assignment')
    rows = assignment.objects.using(schema_editor.connection.alias).filter(
        plan__status='draft', staff__isnull=False,
    ).filter(Q(auto_staff__isnull=True) | ~Q(staff_id=F('auto_staff_id'))).select_related('order')
    for a in rows.iterator():
        order = a.order
        data = [a.staff_id, a.order_id, a.part_no, a.parts_total, str(a.date), a.start_min, a.end_min,
                order.venue_id, order.fingerprint, order.slots, order.extra_minutes]
        a.staff_confirmed = True
        a.staff_confirmation_signature = hashlib.sha256(json.dumps(data, ensure_ascii=True, sort_keys=True, default=str).encode()).hexdigest()
        a.save(using=schema_editor.connection.alias, update_fields=['staff_confirmed', 'staff_confirmation_signature'])


class Migration(migrations.Migration):
    dependencies = [('schauto', '0012_assignment_alternatives_label')]
    operations = [
        migrations.AddField('assignment', 'staff_confirmed', models.BooleanField(default=False, verbose_name='Фотограф подтверждён')),
        migrations.AddField('assignment', 'staff_confirmation_signature', models.CharField(max_length=64, blank=True, default='', verbose_name='Подпись подтверждения фотографа')),
        migrations.RunPython(preserve_manual_choices, migrations.RunPython.noop),
    ]
