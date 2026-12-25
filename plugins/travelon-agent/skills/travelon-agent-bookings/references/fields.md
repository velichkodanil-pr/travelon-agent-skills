# Поля заявки у звіті (для агента)

Нижче — поля, які корисні агентові. У JSON імена полів з підкресленням (`create_date`),
у XML — з дефісом (`create-date`). Деяких полів може не бути: ставтеся до порожнього
значення як до «ще не вказано».

## Загальне
- `id` — номер заявки; `order` — номер у системі (зрідка відрізняється від `id`: шукайте за обома).
- `status` — статус (розділ 4 у SKILL.md).
- `create_date`, `create_hour` — створення; `update_date`, `update_hour` — остання зміна
  (київський час).
- `confirmation_date` — дата підтвердження.
- `valute` — валюта заявки (UAH, EUR). Саме так, `valute`, а не `currency`.
- `comment` — коментар агента.
- `agency` — ваша агенція і співробітник, що створив заявку.
- `email`, `telephone` — контакти заявки (це контакти агенції, не туриста).

## Готель (`hotel`)
`hotel_name`, `category` (`4*`, іноді `4`), `room`, `board` (HB, AI, UAI…), `placement`
(склад номера: `2adl`, `1adl+1chd (0.0-11.99)`), `country`, `country_code`, `region_name`,
`city_name`, `nights`, `from_date`, `to_date`, `provider_order` (номер броні).

Назва одного готелю в різних заявках може писатися по-різному — для підсумків порівнюй
без регістру й слів HOTEL/RESORT.

Дорослих і дітей рахуйте за `placement`, а не лише за списком туристів (список може бути
неповним). Звернення туриста: `Mr`/`Mrs` — дорослий, `Chd` — дитина, `Inf` — немовля.

## Транспорт (`transport`)
- `included_depart`, `included_retur` — чи входить переліт/автобус туди й назад.
- Рейс: `depart_charter_seria` + `depart_charter_nr` (туди), `retur_charter_seria` +
  `retur_charter_nr` (назад). Іноді в `*_charter_nr` потрапляє тип літака — номер рейсу
  це кінцеві цифри. Скрипт це враховує.
- Дати й час: `depart_departure_date`, `depart_time`, `depart_arrival_date`,
  `depart_arrival_time`; `retur_departure_date`, `retur_time`, `retur_arrival_date`,
  `retur_arrival_time`. Час прильоту іноді порожній — це не помилка.
- `terminal_depart`, `terminal_retur`, `terminal_type` (`airport` або автобусний пункт).
- `provider_order` — номер броні перельоту (PNR). Якщо там PNR і дата з часом
  (`YYC45V 24. Nov 2026 / 11:57`) — це броня «на опції»: квиток ще не виписано, і до
  вказаного часу його треба оплатити, інакше бронь згорить.
- Два PNR через `\` або `//` означають іншу авіакомпанію на одному напрямку.
- Номери квитків (`depart_ticket_nr`) здебільшого порожні навіть для виписаних —
  за ними висновків не роби.
- Номер рейсу з заявки може відставати від реального — перед відправкою туристу звір
  із квитком або табло (скіл `travelon-agent-flights`).

## Трансфер (`transfer`)
`included`, `depart_included`, `retur_included`, `depart_type`, `retur_type` (групповий
`GROUP` чи індивідуальний), `depart_date`, `retur_date`, `provider_order`.

## Страховка (`insurance`)
`included`, `from_date`, `to_date`, `insurance_sum`, `policy_nr` (порожній, поки поліс не видано).

## Туристи (`customers[]`)
`title`, `name`, `surname`, `dob`, `nationality`, `telephone` (рідко заповнений).
Є також паспортні дані (`passport`, `passport_expire`, `idno`) — **не виводь їх без
прямого прохання агента**; скрипт їх не показує.

## Платежі й борг (`costs`)
- `fees[]` — платежі туриста: `sum`, `date_paid`, `is_paid`, `paid_type`, `valute`.
- `debt_agency_in_currency` — залишок боргу агента за заявкою у валюті заявки (дорівнює
  ціні для агенції мінус сплачене); `amount_of_debt` — схожий показник.
- У анульованих заявок борг зазвичай 0, навіть якщо лишився штраф.

## Документи (`documents`)
Посилання з'являються за мірою формування в travelon.to:
- `invoices[]` — рахунки (`title`, `url`);
- `confirmation`, `voucher`, `insurance`, `passenger` — по одному посиланню;
- `tickets[]` — квитки, по одному на туриста, `title` = «ПРІЗВИЩЕ ІМ'Я»;
- `attached_files[]` — додаткові файли, зокрема пам'ятка туристу по курорту.

Усі посилання містять ваш ключ. Не пересилайте їх; завантажуйте файл (`docs N --save`).

## Анулювання (лише в анульованих)
- `cancellation_date`, `cancellation_hour`.
- `cancelled_by` — `agent`, `staff` (Travelon), `supplier` або `system`.
- `cancel_reason.reason` — причина зі словника; `cancel_reason.requested` — чи подавав
  агент запит на анулювання в системі; `cancel_reason.text` — текст запиту.

## Перебронювання
- `rebooked_from` — номер початкової заявки, якщо ця створена замість неї.
- `rebooked_to` — номер нової заявки, якщо ця анульована через перебронювання.
- Заповнюються вручну співробітниками Travelon, тож бувають порожніми навіть для реальних
  перебронювань. Причина анулювання «Перебронювання» — додатковий натяк.

## Історія статусів (`status_history[]`)
Кожен запис: `status`, `from_status`, `date`, `hour`, `changed_by`. Для заявок, змінених
до листопада 2026, історія може бути порожньою.
