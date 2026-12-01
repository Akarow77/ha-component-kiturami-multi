# 귀뚜라미 IoT 멀티 매니저 for Home Assistant

[![GitHub Release](https://img.shields.io/github/v/release/Akarow77/ha-component-kiturami-multi)](https://github.com/Akarow77/ha-component-kiturami-multi/releases)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/docs/faq/custom_repositories/)
[![Tests](https://github.com/Akarow77/ha-component-kiturami-multi/actions/workflows/tests.yml/badge.svg)](https://github.com/Akarow77/ha-component-kiturami-multi/actions/workflows/tests.yml)

귀뚜라미 **각방제어기 + IoT 멀티 매니저**의 방들을 Home Assistant에서 방마다 하나의 온도조절기(Climate) 엔티티로 보고 제어하는 비공식 통합 구성요소입니다.

> [!IMPORTANT]
> **권리포기각서:** 본 프로젝트는 개인이 만든 비공식 프로젝트입니다. 본 프로젝트의 개발 및 저장소 운영은 **(주)귀뚜라미 및 그 계열사와 무관하며**, 공식 지원이나 승인을 받지 않았습니다. 본 프로젝트는 어떠한 보증도 없이 제공되며, 설치와 사용으로 발생하는 책임은 각 사용자에게 있습니다.

## 주요 기능

- 멀티 매니저 계정에 등록된 각방 조절기를 자동으로 찾아 방마다 Climate 엔티티 생성
- 방별 현재 온도·설정 온도 조회, `난방 중`·`대기`·`꺼짐` 상태 기록
- 방별 난방 켜기·끄기, 희망 온도 설정(5~45°C, 1°C 단위), 외출 모드
- **거실(온수 겸용) 제어기는 끌 때 전원 대신 최저온도로 내려 온수 유지**
- Apple 홈킷 등에서 들어오는 0.5°C 단위 설정을 정수 온도로 보정
- 귀뚜라미 서버의 짧은 장애(매시 정각 지연, 502/503) 동안 직전 상태 유지
- 비밀번호 변경 시 재인증, 진단 정보 다운로드, 동기화 간격 변경

단독 온도조절기, 목욕 모드, 예약 모드는 지원하지 않습니다.

## 설치

### HACS (권장)

[![HACS 저장소 열기](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=Akarow77&repository=ha-component-kiturami-multi&category=integration)

버튼이 동작하지 않으면 HACS → 우측 상단 메뉴 → `사용자 저장소`에 아래 주소를 `Integration` 유형으로 추가합니다.

```text
https://github.com/Akarow77/ha-component-kiturami-multi
```

설치한 뒤 Home Assistant를 재시작합니다.

### 수동 설치

[최신 릴리스](https://github.com/Akarow77/ha-component-kiturami-multi/releases/latest)의 `custom_components/kiturami_multi` 폴더를 Home Assistant의 `/config/custom_components/kiturami_multi`로 복사하고 Home Assistant를 재시작합니다.

## 설정

[![통합 구성요소 추가](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=kiturami_multi)

`설정` → `기기 및 서비스` → `통합 구성요소 추가`에서 `귀뚜라미 IoT 멀티 매니저`를 선택하고, 멀티 매니저 앱의 아이디와 비밀번호를 입력합니다. 계정에서 각방 조절기를 찾지 못하면 설정이 끝나지 않습니다.

설치 후 통합 구성요소의 `구성` 메뉴에서 다음을 바꿀 수 있습니다.

| 옵션 | 기본값 | 설명 |
| --- | --- | --- |
| 동기화 간격 (분) | 1 | 모든 방의 상태를 한 번에 조회하는 간격 (1~60분) |
| 끌 때 전원 대신 최저온도로 설정할 방 | 이름에 `거실`이 있는 방 | [거실(온수) 제어기](#거실온수-제어기) 참고 |

비밀번호를 바꾸면 Home Assistant가 재인증 알림을 띄웁니다. 알림에서 새 비밀번호만 입력하면 됩니다.

## 엔티티

멀티 매니저 아래의 방마다 `climate` 엔티티가 하나씩 생기고, 같은 보일러의 방들은 하나의 기기로 묶입니다. 방 이름은 앱에 등록된 이름을 쓰며, 이름이 없으면 `각방 01` 형식으로 표시됩니다.

| 항목 | 값 |
| --- | --- |
| HVAC 모드 | `heat` (난방), `off` (꺼짐) |
| 프리셋 | `난방`, `외출` |
| HVAC 동작 (`hvac_action`) | `heating` (난방 중), `idle` (대기), `off` (꺼짐) |
| 온도 범위 | 5~45°C, 1°C 단위 |
| 추가 속성 | `parent_id`, `node_id`, `room_id`, `device_mode`, `heat_temperature`(거실만) |

`난방 중`은 실제 버너 점화 신호가 아닙니다. 멀티 매니저 API가 그 신호를 주지 않기 때문에, 공식 앱과 같이 현재 온도가 설정 온도보다 낮으면 난방 요청 중으로 판단합니다. 이 상태는 Home Assistant 히스토리에 자동으로 기록됩니다.

### 거실(온수) 제어기

거실 제어기는 보일러 온수와 연결되어 있어 전원을 끄면 온수도 나오지 않습니다. 그래서 거실로 지정된 방은 다르게 동작합니다.

| 동작 | 일반 방 | 거실(온수) 방 |
| --- | --- | --- |
| 끄기 | 방 전원 끄기 | 설정 온도를 최저온도(5°C)로 내림, `꺼짐`으로 표시 |
| 켜기 | 방 전원 켜기 | 직전 설정 온도로 복원 |
| 온도를 5°C로 설정 | 5°C로 난방 | `꺼짐`으로 표시 |

복원할 온도는 `heat_temperature` 속성에 저장되며 Home Assistant를 재시작해도 유지됩니다. 거실로 지정할 방은 `구성` 메뉴에서 바꿀 수 있습니다.

### Apple 홈킷에서 0.5°C 단위가 보일 때

Home Assistant의 홈킷 브리지는 모든 온도조절기를 0.1°C 단위로 홈킷에 등록하므로, 홈 앱에는 0.5°C 단위가 그대로 보입니다. 귀뚜라미 조절기는 1°C 단위만 지원하기 때문에 이 통합은 0.5°C 값을 항상 올림해서 보냅니다(22.5°C → 23°C). 설정 직후 Home Assistant와 홈 앱 모두 실제로 설정된 정수 온도로 바뀝니다.

## 자동화 예시

밤에는 방 난방을 끄고 거실은 온수만 유지하는 예시입니다. 거실은 `off`로 꺼도 최저온도로 설정되어 온수가 계속 나옵니다.

```yaml
automation:
  - alias: 밤에 난방 끄기
    triggers:
      - trigger: time
        at: "01:00:00"
    actions:
      - action: climate.turn_off
        target:
          entity_id:
            - climate.living_room # 거실 엔티티 ID로 바꾸세요
            - climate.room_1 # 1번방 엔티티 ID로 바꾸세요
```

실제 엔티티 ID는 `설정` → `기기 및 서비스` → `엔티티`에서 확인하세요.

## 동기화와 서버 오류

- 모든 방은 동기화 간격마다 한 번에 차례로 조회됩니다.
- 귀뚜라미 서버는 매시 정각 무렵 응답이 늦거나 502/503 오류를 자주 냅니다. 이런 일시적 오류는 5초 뒤 한 번 다시 시도합니다.
- 조회에 실패해도 2번까지는 직전 상태를 그대로 보여주고, 3번 연속 실패하면 `사용 불가`로 바뀝니다.
- 서버에 연결되지 않으면 남은 방 조회를 건너뛰고 다음 주기에 다시 시도합니다.
- 실패는 방이 `사용 불가`가 될 때 한 번, 복구될 때 한 번만 로그에 남습니다.

## 문제 해결

### 진단 정보

`설정` → `기기 및 서비스` → `귀뚜라미 IoT 멀티 매니저` → 메뉴 → `진단 정보 다운로드`로 방 목록과 서버 응답을 받을 수 있습니다. 아이디·비밀번호와 제어기 일련번호는 빠져 있습니다. 이슈를 올릴 때 첨부해 주세요.

### 디버그 로그

서버와 주고받는 내용을 보려면 `configuration.yaml`에 다음을 추가하고 재시작합니다. 로그인 응답은 기록되지 않습니다.

```yaml
logger:
  logs:
    custom_components.kiturami_multi: debug
```

문제는 [이슈](https://github.com/Akarow77/ha-component-kiturami-multi/issues)로 알려 주세요.

## 제한 사항

- 공개되지 않은 제조사 API를 사용합니다. API는 사전 고지 없이 변경되거나 차단될 수 있습니다.
- `귀뚜라미 IoT 멀티 매니저 2.8.4`의 통신 구조를 분석해 만들었습니다. 계정과 기기 조합에 따라 응답 필드가 다를 수 있으며, 현재 방식과 구형 멀티룸 방식의 로그인·조회를 자동으로 맞춥니다.
- 상태는 클라우드에서 주기적으로 가져오므로 공식 앱에서 바꾼 내용은 다음 동기화 때 반영됩니다.

## 개발

```bash
python -m pip install -r requirements_test.txt
python -m pytest -v
ruff check .
ruff format --check .
```

GitHub Actions에서 테스트와 함께 hassfest, HACS 검사를 실행합니다. 변경 사항은 [CHANGELOG.md](CHANGELOG.md)에서 확인할 수 있습니다.
