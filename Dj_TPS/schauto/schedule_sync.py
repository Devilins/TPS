"""Перечитывание заказов и перенос ручных назначений в CRM при применении расчёта."""
from collections import defaultdict
from dataclasses import dataclass, field

from django.db.transaction import atomic

from tph_system.models import Schedule, Staff, WorkVacSchedule

from .availability import day_availability
from .gsheet import SheetError
from .importer import run_import
from .mapping import PERSON_UNMATCHED, Resolver
from .models import ManualScheduleSync, PhotoOrder
from .parsers import split_people
from .planner import find_problems
from .planning import fixed_parts, route_minutes
from .tabsource import ApiSource


@atomic
def refresh_orders(run, client=None):
    """При неполном чтении отменяем импорт целиком: применять устаревшие назначения нельзя."""
    source = ApiSource(factory=(lambda brand: client) if client is not None else None)
    report = run_import(date_from=run.date_from, date_to=run.date_to, source=source)
    if report.errors or report.failed_tabs:
        raise SheetError('Не удалось перечитать заказы перед применением. ' + report.summary())


@dataclass
class ManualInput:
    # Один элемент на сотрудника и заказ, даже если у заказа несколько частей.
    entries: list[tuple[PhotoOrder, Staff, int]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    skipped: int = 0


def collect_manual(run, config):
    result = ManualInput()
    staff = {s.pk: s for s in Staff.objects.filter(staff_type='Выездной', dism_status='Работает')}
    done = set(run.assignments.filter(sheet_status__in=('written', 'already')).values_list('order_id', flat=True))
    orders = {o.pk: o for o in PhotoOrder.objects.filter(
        date__range=(run.date_from, run.date_to), venue__is_active=True, status=PhotoOrder.STATUS_ASSIGNED
    ).exclude(pk__in=done).select_related('venue__store', 'photographer').prefetch_related('photographers')}
    parts, _ = fixed_parts(run.date_from, run.date_to, list(staff))
    parts = [(sid, p) for sid, p in parts if p.order_id in orders]
    grouped = defaultdict(list)
    for sid, part in parts:
        grouped[(part.order_id, sid)].append(part)
    records = {(r.staff_id, r.date): r for r in WorkVacSchedule.objects.filter(
        staff_id__in=staff, date__range=(run.date_from, run.date_to))}
    resolver = Resolver()
    known_orders = {oid for oid, sid in grouped}
    for order in orders.values():
        unknown = [name for name in split_people(order.photographer_raw) if resolver.person(name)[0] == PERSON_UNMATCHED]
        if unknown:
            result.notes.append(f'{order}: не сопоставлены фотографы: {", ".join(unknown)} — в график не перенесены')
            result.skipped += len(unknown)
        elif order.pk not in known_orders:
            result.notes.append(f'{order}: нет работающего выездного фотографа — пропущен')
            result.skipped += 1
    for (oid, sid), own_parts in grouped.items():
        order, person = orders[oid], staff[sid]
        result.entries.append((order, person, min(p.start for p in own_parts)))
        rec = records.get((sid, order.date))
        avail = day_availability(rec.staff_wrk_status if rec else None, rec.time_availiable if rec else None)
        if avail.blocked or not avail.ok or any(not avail.covers(p.start, p.end) for p in own_parts):
            result.notes.append(f'{order}, {person}: ручное назначение вне доступности ({avail.blocked or avail.describe()}) — перенос разрешён')
        if order.venue.store_id is None:
            result.notes.append(f'{order}, {person}: нет фототочки в ERP — график не нужен')
    # У ручных назначений конфликты являются предупреждениями, не блокируют перенос.
    routes = route_minutes()
    for sid in staff:
        own = [(s, p) for s, p in parts if s == sid]
        for key, problems in find_problems(own, [], lambda a, b: routes.get((a, b)), config).items():
            result.notes.extend(f'{staff[sid]}: ручное назначение — {p.text}' for p in problems)
        per_day = defaultdict(set)
        for _, p in own:
            per_day[p.date].add(p.order_id)
        limit = staff[sid].max_orders_per_day
        for day, ids in per_day.items():
            if limit and len(ids) > limit:
                result.notes.append(f'{staff[sid]} {day:%d.%m}: вручную назначено {len(ids)} заказов при лимите {limit}')
    broken = PhotoOrder.objects.filter(date__range=(run.date_from, run.date_to), status=PhotoOrder.STATUS_NEEDS_FIX).exclude(photographer_raw='')
    for order in broken:
        result.notes.append(f'{order}: ручное назначение пропущено — нужно исправить центр или время заказа')
        result.skipped += 1
    result.notes = list(dict.fromkeys(result.notes))
    return result


def sync_manual(run, manual, first_start, notes):
    """Вызывается в транзакции применения. Эти смены откат распределения сохраняет."""
    counts = {'manual': len(manual.entries), 'manual_schedule': 0, 'manual_skipped': manual.skipped}
    needed = {(staff.pk, order.date, order.venue.store_id) for order, staff, _ in manual.entries if order.venue.store_id}
    cache = {}
    if needed:
        cache = {(r.staff_id, r.date, r.store_id): (r, False) for r in Schedule.objects.filter(
            staff_id__in={k[0] for k in needed}, date__in={k[1] for k in needed}, store_id__in={k[2] for k in needed})}
    previous = {(s.order_id, s.staff_id): s for s in run.manual_syncs.all()}
    synced = []
    for order, staff, start in manual.entries:
        row, created = None, False
        if order.venue.store_id:
            key = (staff.pk, order.date, order.venue.store_id)
            if key not in cache:
                row, created = Schedule.objects.get_or_create(
                    staff=staff, date=order.date, store_id=order.venue.store_id,
                    defaults={'position': 'Выездной фотограф', 'work_time': f'{first_start[key] // 60:02d}:{first_start[key] % 60:02d}'})
                cache[key] = (row, created)
                counts['manual_schedule'] += created
            row, created = cache[key]
            if not created and row.position != 'Выездной фотограф':
                notes.append(f'{staff} {order.date:%d.%m}: существующая роль «{row.position}» оставлена без изменений')
        old = previous.get((order.pk, staff.pk))
        status = 'created' if created or (old and old.schedule_id == getattr(row, 'pk', None) and old.status == 'created') else 'exists'
        synced.append(ManualScheduleSync(plan=run, order=order, staff=staff, schedule=row, start_min=start,
                                         status=status if row else 'no_store'))
    ManualScheduleSync.objects.bulk_create(synced, update_conflicts=True, unique_fields=['plan', 'order', 'staff'],
                                           update_fields=['schedule', 'start_min', 'status'])
    return counts
