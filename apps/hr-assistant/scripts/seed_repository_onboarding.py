"""Seed only the fictional onboarding roster in the repository demo."""
from pathlib import Path
import json

from operations import onboarding, store
from operations.onboarding_delivery import load_settings
from server.hr_data_policy import require_employee_database

ROOT = Path(__file__).resolve().parents[1]
OWNER = 'onboarding@klink-demo.test'
FIRST_DAY = ('first_day_time', 'first_day_place', 'preparation')


def main():
    require_employee_database()
    settings = load_settings()
    if settings.mode != 'preview' or settings.gmail_sender != OWNER:
        raise SystemExit('Run this seed through the repository demo launcher.')
    fixture = json.loads((ROOT/'demo-data/new-hires.json').read_text(encoding='utf-8'))
    store.init()
    onboarding.init()
    day = fixture['starts_on']
    existing = {item['hire_number']: item for item in onboarding.employee_roster(OWNER, day)}
    registrations, updates = [], []
    for index, item in enumerate(fixture['entries'], 1):
        hire_number = item['hire_number']
        current = existing.get(hire_number)
        if not current:
            registration = {key: value for key, value in item.items() if key not in FIRST_DAY}
            registrations.append(dict(registration, recipient=f'newhire-{index:02d}@klink-demo.test'))
        if not current or not current['welcome']:
            update = {key: item[key] for key in FIRST_DAY if not current or not current[key]}
            if update:
                updates.append(dict(update, hire_number=hire_number))
    if registrations:
        onboarding.register_employee_roster(OWNER, registrations)
    if updates:
        onboarding.save_first_day(OWNER, day, updates)


if __name__ == '__main__':
    main()
