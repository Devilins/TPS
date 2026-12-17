"""Пересчёт черновика без записи в Google-таблицы и график."""
from dataclasses import fields

from django.db.transaction import atomic

from tph_system.models import ImplEvents
from .models import Assignment, PlanRun
from .planner import PlannerConfig, plan
from .planning import collect, _fixed_display
from .confirmations import photographer_signature


@atomic
def replan(run, user):
    run = PlanRun.objects.select_for_update().get(pk=run.pk)
    old = list(run.assignments.select_related('order__venue'))
    if run.status != PlanRun.STATUS_DRAFT or any(a.is_done or a.schedule_status == 'created' for a in old):
        raise ValueError('Перераспределять можно только черновик без записей в таблицы и график.')
    data = collect(run.date_from, run.date_to)
    by_key = {p.key: p for p in data.parts}
    pinned = []
    pinned_keys = set()
    for a in old:
        if not a.staff_confirmed or a.staff_id is None:
            continue
        key = f'{a.order_id}:{a.part_no}'
        p = by_key.get(key)
        if (p is None or (p.date, p.start, p.end, p.parts_total) != (a.date, a.start_min, a.end_min, a.parts_total)
                or (a.staff_confirmation_signature and a.staff_confirmation_signature != photographer_signature(a))):
            raise ValueError(f'Закреплённый заказ №{a.order_id}, часть {a.part_no}, изменился. Сними закрепление и проверь импорт.')
        pinned.append((a.staff_id, p))
        pinned_keys.add(key)
    external_fixed = _fixed_display(data)
    known = {f.name for f in fields(PlannerConfig)}
    config = PlannerConfig(**{k: v for k, v in run.config.items() if k in known})
    result = plan([p for p in data.parts if p.key not in pinned_keys], data.staff,
                  data.fixed + pinned, data.travel, data.familiarity,
                  run.date_from, run.date_to, config, week_load=data.week_load)
    keep = {a.pk for a in old if f'{a.order_id}:{a.part_no}' in pinned_keys}
    for entry in result.entries:
        p = entry.part
        a, _ = Assignment.objects.update_or_create(
            plan=run, order_id=p.order_id, part_no=p.part_no,
            defaults=dict(date=p.date, start_min=p.start, end_min=p.end, parts_total=p.parts_total,
                          staff_id=entry.staff_id, auto_staff_id=entry.staff_id, staff_confirmed=False, staff_confirmation_signature='',
                          need=round(entry.need, 2), cost=round(entry.cost, 2), candidates=entry.candidates,
                          reasons=entry.reasons, alternatives=entry.alternatives, rejected=entry.rejected),
        )
        keep.add(a.pk)
    run.assignments.exclude(pk__in=keep).delete()
    assigned = run.assignments.filter(staff__isnull=False)
    unassigned = run.assignments.filter(staff__isnull=True)
    run.summary = dict(orders=data.orders_planned, parts=run.assignments.count(),
                       assigned=assigned.count(), unassigned=unassigned.count(),
                       orders_unassigned=unassigned.values('order_id').distinct().count(),
                       fixed_orders=len({p.order_id for _, p in data.fixed}), staff=len(data.staff),
                       total_cost=round(result.total_cost, 1), passes=result.passes)
    run.fixed = external_fixed
    run.warnings = data.warnings + [f'Нет маршрута {a} → {b}: принято {config.default_travel_min} мин'
                                    for a, b in result.defaulted_routes]
    run.save(update_fields=['summary', 'fixed', 'warnings'])
    # Подтверждения дороги сохраняются только для прежних, всё ещё актуальных проблем.
    from .applying import validate_plan
    check = validate_plan(run)
    live = {p.sig for problems in check.row_confirmed.values() for p in problems}
    run.confirmed = {key: value for key, value in run.confirmed.items() if key in live}
    run.save(update_fields=['confirmed'])
    ImplEvents.objects.create(event_type='Schauto_Plan_Replan', status='Успешно', solved='Да',
                              event_message=f'Перераспределение №{run.pk}: закреплено {len(pinned)}, '
                                            f'назначено {assigned.count()}, без исполнителя {unassigned.count()}.',
                              user_edited=user)
    return run
