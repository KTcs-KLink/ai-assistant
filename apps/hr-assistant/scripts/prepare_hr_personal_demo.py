"""Provision private local accounts; never writes external databases or prints passwords."""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from server.hr_identity import provision, upgrade_personal

if __name__=='__main__':
    if '--upgrade' in sys.argv:
        upgrade_personal()
    else:
        provision()
    print('개인별 시연 계정과 본인 자료 저장소를 준비했습니다.')
