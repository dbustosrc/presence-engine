# Historial de cambios

## 1.1.7 — Blindaje de teléfono olvidado, sostén físico con cámara `person` y fin del bucle `12 s / 1 s`

- **Blindaje de teléfono olvidado en cuarto con radar vacío:** mientras la habitación actual mantiene presencia física activa (radar o cámara `person`), un BLE que apunta a una habitación confirmada vacía por radar (`Office = off`) ya no vence el `physical_hold` tras `12 s` ni permite que visitantes en `Hallway` o mascotas en cuartos adyacentes arranquen la ubicación; al vaciarse momentáneamente el cuarto actual, la guardia `ble_target_empty_radar` (`12 s`) inicia limpia desde `0 s` y al regresar físicamente al cuarto del teléfono (`msr_office = on`) cede de inmediato.
- **Sostén físico con cámara `person` (`_is_physically_occupied`):** cubre baches momentáneos de radar (p. ej. `MTR-1 Kitchen`) cuando la cámara de zona confirma `person` (nunca `pet`).
- **Protección de `virtual_hold` frente a radar confirmado vacío:** tras un reinicio de Home Assistant, un `virtual_hold` restaurado no salta en `0.4 s` hacia una habitación cuyo radar ya reporta vacío mientras cargan las señales físicas.
- **Eliminación del bucle `12 s / 1 s` (`ble_yielded_from_area`):** cuando una habitación con radar activo cede tras `12 s` de BLE sostenido en un área adyacente (p. ej. `office → hallway`), `_apply_physical_fusion` no revierte el cambio `1 s` después mientras el BLE permanezca estable en el área destino.

## 1.1.6 — Seguridad de event-loop (`@callback`), consenso GPS/away, anti-rebote BLE simétrico y veto radar para Wi-Fi

- **Seguridad del bucle de eventos de Home Assistant (`@callback`):** decorados `_on_state_change`, `_on_mqtt_message`, `_flush_coalesced_batch` y `_on_deadline` en `HaPresenceRuntime` (y `_provide_payload` en `HaStateStoreRepository`) con `@callback` para que `HassJob` los clasifique como `Callback` en el hilo principal del event-loop y nunca los despache a un hilo Executor al programar `loop.call_later`. Incluye prueba de regresión nativa con `HassJobType.Callback` y depuración de asyncio en Docker HA.
- **Consenso `HOME_SCOPE` para salida rápida (`has_explicit_away`):** un tracker GPS secundario inactivo o obsoleto (`not_home`) ya no recorta `away_grace_ttl_s` (`90 s`) a `ble_unknown_debounce_s` (`12 s`) mientras `person.*` u otro GPS configurado siga reportando `home`, eliminando caídas breves a `away` en transiciones sin señal BLE (p. ej. llegada por garaje).
- **Anti-rebote BLE simétrico (`3 s`) y guardia de radar confirmado vacío:** las transiciones puras por BLE sin respaldo físico en origen ni destino exigen `3 s` continuos (y `12 s` si el cuarto destino tiene radar confirmado vacío), preservando el `source_tier` original para evitar escrituras espurias en el Recorder; cualquier activación de radar, cámara, rostro o borrado de `virtual_hold` sigue respondiendo en `0 s`.
- **Veto de radar vacío en respaldo Wi-Fi (Tier 4):** `PhysicalAreaState.radar_reported` distingue habitaciones con radar reportando vacío activo de áreas sin telemetría radar; el respaldo Wi-Fi ya no asigna a una persona a un cuarto con radar confirmado vacío, reportando `home` con honestidad.

## 1.1.5 — Prioridad de retención sobre Wi-Fi AP estático y estabilidad ante doble radar activo

- **Protección de habitaciones confirmadas frente a Wi-Fi AP de respaldo:** `IdentityLocationResolver` ya no permite que un AP Wi-Fi (Tier 4, p. ej. `Hallway`) desplace una habitación confirmada por BLE/físico (`master_bedroom`, `guest_bedroom` o cualquier cuarto dentro de `virtual_hold`) cuando BLE hace una pausa > `12 s`. Wi-Fi sigue operando al 100 % para personas sin BLE o sin habitación confirmada previa.
- **Estabilidad ante doble ocupación física simultánea (`8 s`):** cuando tanto el radar del cuarto actual (p. ej. `kitchen`) como el radar de un cuarto adyacente (p. ej. `living_room` ocupado por una mascota o segunda persona) están activos a la vez, se exigen `8 s` continuos de BLE en el cuarto destino antes de cambiar, eliminando oscilaciones rápidas `kitchen ↔ living_room` mientras se conserva el cambio instantáneo (`0 s`) apenas el radar del cuarto actual queda vacío.

## 1.1.4 — Continuidad de dormitorios sin sensores físicos sin saltos a `home`/`away`

- **Conservación de `last_area_id` ante expiración de `virtual_hold` y TTL de GPS:** `IdentityLocationResolver` mantiene la última habitación conocida mientras la persona sigue en casa (solo se limpia al salir realmente a `away`), evitando que el vencimiento de un GPS estático (`900 s`) dispare un falso estado `away` tras expirar `virtual_hold`.
- **Retención limpia en habitaciones sin radar ni cámara (`master_bedroom`, `guest_bedroom`):** `Topology.is_physically_monitored()` distingue áreas con radar o cámara (`camera_monitored_areas` + `radar_monitored_areas`) de dormitorios sin ningún sensor físico. Si el teléfono se apaga o desconecta en un dormitorio sin sensores y no hay GPS `not_home`, se conserva la habitación (`is_virtual_hold = True`) sin caer a `home` ni `away`, y se limpia al instante al aparecer en otra habitación (p. ej. `hallway` por rostro o `office` por radar).

## 1.1.3 — Protección contra micro-saltos BLE hacia habitaciones con radar vacío

- **Guardia de transición hacia cuartos con radar vacío en `IdentityLocationResolver`:** si una persona sale de una habitación confirmada (p. ej. `living_room` hacia las escaleras) mientras BLE aún arrastra un blip hacia una habitación monitoreada por radar cuyo radar está confirmado vacío (`mtr_kitchen = 0`), el motor retiene la habitación actual durante `ble_unknown_debounce_s` (`12 s`) en lugar de producir un micro-salto de `1 s` hacia la habitación vacía; sigue cediendo al instante (`0 s`) si ese radar se activa o si BLE cambia a un cuarto sin radar (como `hallway`) y nunca bloquea el borrado inmediato de un `virtual_hold`.

## 1.1.2 — Marca temporal causal de detección facial (sin regresión por rostros tardíos)

- **Correlación por `id` contra `frigate/events` en `FrigateFaceAdapter`:** guarda una caché acotada (`256` eventos) con `start_time`, `frame_time`, `end_time` y área resuelta por zonas. Al llegar un reconocimiento facial en `frigate/tracked_object_update` o `presence_engine/frigate_face/highres`, utiliza la **marca temporal real de detección** (no la hora tardía de reconocimiento o llegada MQTT), recupera las zonas del evento aunque el payload facial no las incluya, filtra mensajes `type != "face"` y descarta de inmediato eventos ya caducados.
- **No-regresión temporal causal en `IdentityLocationResolver`:** si una persona pasa de `kitchen` a `living_room` y el reconocimiento facial de `kitchen` llega después de que BLE/radar ya la ubicó en `living_room`, se compara la marca temporal de detección (`detection_ts`) contra la entrada/evidencia actual (`area_entered_at` y `ble.observed_at`) y se descarta al instante (`0 s`) sin sobrescribir `living_room`.

## 1.1.1 — Invalidación física de rostro y protección de habitación con radar activo

- **Invalidación física inmediata del anclaje facial (`face_hold_s`):** un reconocimiento facial previo ya no congela a la persona en la habitación original si han pasado más de `5 s`, el radar/cámara de esa habitación confirma vacío físico y existen señales físicas o BLE más recientes en otra habitación (eliminando retenciones fantasmas y duplicados `cnt = 2` en recorridos de regreso).
- **Protección de la habitación actual confirmada por radar (`Physical > BLE`):** si la habitación confirmada mantiene ocupación física activa, los saltos breves de BLE sin respaldo físico hacia habitaciones vacías o sin radar (p. ej. `Office -> Hallway` o `Living Room -> Guest Bedroom` de `2–4 s`) son filtrados manteniendo un solo ocupante real; si otra persona/visitante permanece en el cuarto original, un BLE sostenido durante `ble_unknown_debounce_s` (`12 s`) cede limpiamente el cambio sin quedarse atascado.

## 1.1.0 — Configuración gráfica paso a paso y opciones de tiempos del motor

- **Formularios gráficos nativos en Config Flow / Reconfigurar:** menú interactivo bilingüe (EN/ES) con selectores nativos de Home Assistant para gestionar **Personas y sus sensores** (`person.*`, Bermuda, Wi-Fi, GPS con TTL y nombres de rostro Frigate desde una sola pantalla), **Áreas y adyacencia**, **Sensores de área y fuentes** (incluyendo radares multizona MTR) y **Cámaras Frigate** (zonas y PTZ), manteniendo **Importar / Exportar JSON** como opción alternativa avanzada.
- **Tiempos del motor configurables desde Opciones:** expuestos en sección colapsable los parámetros de `EnginePolicies` (`ble_unknown_debounce_s`, `away_grace_ttl_s`, `virtual_hold_ttl_s`, `face_hold_s`, `source_health_debounce_s`) con recarga automática sin reiniciar Home Assistant.
- **Separación modular (`infrastructure/config_draft.py`):** toda la mutación y validación del borrador queda aislada en `ConfigDraft`, con cobertura unitaria independiente y pruebas nativas de serialización de todos los formularios en Docker HA `2026.10`.

## 1.0.1 — Salida causal sin eco GPS, retención corporal con teléfono apagado y debounce de salud

- **Frescura GPS y eliminación de "eco congelado" en `person.*`:** `GpsTrackerAdapter` respeta `expires_after_seconds` y `timestamp_attribute`; si `person.*` replica un GPS configurado que ya caducó o es anterior a la salida local (Wi-Fi/BLE inactivos y último cuarto con radar confirmado vacío), no retiene falsamente el estado `home`.
- **Retención por cuerpo físico (`physical_hold`) con teléfono apagado:** si una persona apaga el teléfono o se queda sin batería en un cuarto con radar o cámara activos, su cuerpo físico la mantiene confirmada en esa habitación sin pasar a `away` ni caducar el hold virtual.
- **Honestidad en cuartos sin radar:** si se pierde BLE/Wi-Fi en una habitación sin radar (p. ej. dormitorio) y ningún GPS confirma salida exterior, el motor no inventa una salida falsa.
- **Debounce de salud de fuentes (`15 s`):** `SignalStabilizer` filtra micro-cortes de `1–3 s` en sensores de infraestructura para evitar parpadeos en `binary_sensor.home_presence_coverage_degraded`.
- **Migración limpia de `.storage` v1 → v2:** implementada `_async_migrate_func` en `HaStateStoreRepository` para evitar el error puntual en el primer arranque tras actualizar desde `v0.5.x`.

## 1.0.0 — Rediseño Clean Architecture, salidas decididas y Recorder ligero

- **Arquitectura limpia (Clean Architecture + SOLID + Patrones):** reescritura modular en 4 capas estrictas (`domain/`, `application/`, `adapters/`, `infrastructure/`) con regla de dependencias verificada por pruebas AST (`tests/test_architecture_boundaries.py`), reduciendo el código base en ~65 %.
- **Salidas públicas binarias/decididas:** la incertidumbre y las puntuaciones permanecen estrictamente internas. Los sensores principales publican ocupación binaria (`on`/`off`), conteos enteros exactos y una única ubicación por persona (`<area_id>`, `home` o `away`), eliminando intervalos `[min, max]` y estados `possible`/`continued`.
- **Jerarquía estricta y cero duplicación (`Face > Physical > BLE > Wi-Fi > HomeScope`):** Wi-Fi actúa solo como último respaldo cuando no existe rostro, radar ni BLE; cada persona aparece como máximo en un área.
- **Borrado inmediato de presencia virtual:** cualquier detección jerárquicamente válida en otra habitación elimina al instante el hold virtual anterior.
- **Cero caídas falsas a `away` / `unknown`:** separación de estado doméstico y habitación, filtro anti-parpadeo BLE de 12 s y aceptación directa de `person.*` con GPS.
- **Fusión física radar/cámara + BLE:** confirmación física, veto de habitaciones vacías con radar y cobertura de áreas sin proxy BLE (como `dining_room`).
- **Recorder, disco y CPU ligeros:** eliminación de `revision`/`snapshot_id` en atributos por persona y por área, supresión de escritura por entidad sin cambios (0 filas/día para personas ausentes), entidades diagnósticas deshabilitadas por defecto (`comparison_mode = false`), coalescencia de ráfagas de 200 ms, temporizador único guiado por eventos (sin polling), presenter memoizado por revisión y `.storage` compacto (< 1 KB frente a ~994 KB en `0.5.39`).
- **Limpieza de alcance:** retirados `auxiliary_activity` (luces/multimedia), cliente HTTP de catálogo facial de Frigate, notificaciones persistentes de descubrimiento y proyecciones exclusivas de UI (`display_presences`). Compatibilidad directa con configuraciones JSON `schema_version: 1`.

## 0.5.39 — Asociación visual compatible con telemetría radar

- Aplica la misma vinculación visual y continuidad BLE a los anclajes respaldados por medidas radar. La telemetría adicional ya no excluye esa ruta ni permite que un área BLE desconocida destruya una asociación corporal todavía corroborada.
- Vincula el objetivo visual concreto sin duplicar su conteo y conserva los canales, relojes y fuentes del anclaje radar. Una llegada respaldada inicialmente por radar puede incorporar después el objetivo visual, sin tratar el contador previo como una identidad reconocida.
- Mantiene vaciado de origen, desplazamiento medido, prioridad facial, límites temporales y retirada por contradicción. No modifica calibraciones ni convierte un teléfono quieto, una mascota o un visitante independiente en el propietario.

## 0.5.38 — Asociación temporal entre trayectoria BLE y cuerpo visual

- Una referencia BLE personal medida y un agregado corporal pueden preparar un anclaje provisional sin exigir coordenadas de radar. Solo un vaciado medido del origen, desplazamiento entre receptores independientes y llegada visual compatible permiten una asociación personal probable de confianza media; la coincidencia estática no reconoce a nadie.
- Una etiqueta de área BLE desconocida o fluctuante ya no destruye una trayectoria visual corroborada mientras sus distancias y evidencia corporal sigan siendo compatibles. Conserva los relojes originales de identidad y movimiento; los fotogramas actuales aportan su propio reloj espacial.
- Vincula el objetivo visual concreto para evitar contarlo de nuevo como visitante. Conserva otros objetivos y población adicional. Los huecos de cámara requieren presencia física continua y señal vigente, caducan como máximo a los 90 segundos del último fotograma asociado y no se renuevan por contadores o radio quietos.
- Una identidad corporal contradictoria, separación medida, vaciado, pérdida de soporte o reinicio retiran la asociación. Los cambios de objetivo requieren finalización del anterior, continuidad física compatible y un único candidato; no hay reidentificación facial ni nueva certeza biométrica.

## 0.5.37 — Solapamiento explícito entre dispositivo y presencia corporal

- Expone identidades posibles para una presencia corporal anónima agregada compatible con una referencia BLE personal vigente. La coincidencia no confirma identidad, teléfono transportado ni un individuo adicional; conserva fuentes, relojes y límites de conteo originales.
- Añade una proyección de presentación que agrupa la alternativa de un único propietario con su evidencia corporal, conservando todas las hipótesis en la proyección de diagnóstico. Varias identidades posibles, objetivos visuales distintos, animales compatibles, poblaciones múltiples, contradicciones y pérdida de soporte no se ocultan mediante una asociación automática.
- No modifica la confianza facial, las ventanas temporales, la ocupación física ni los consumidores de control. Las interfaces existentes pueden seguir usando el contrato anterior; las nuevas vistas deben explicar la incertidumbre y el origen de la evidencia agrupada.

## 0.5.36 — Dispositivos, cuerpos y corroboración AP conservadora

- Un dispositivo registrado y un cuerpo anónimo coincidentes ya no se convierten por sí solos en una persona exacta. Conserva el cuerpo, la identidad inferida y el intervalo; un contador anónimo tampoco renueva la ubicación personal recordada. Una trayectoria personal reciente con dispositivo y cuerpo compatibles puede seguir refinándose como asociación de confianza media, no identificación.
- La posible separación de un teléfono no descuenta cuerpos detectados independientemente en otras áreas. El intervalo puede ser más amplio cuando falta identidad corporal; no oculta visitantes ni inventa una habitación personal histórica a partir de un radar y un teléfono.
- Una referencia BLE débil respaldada por mediciones sigue disponible ante cuerpos anónimos, sin elevarse a presencia corporal ni perder su reloj original. Un cuerpo identificado más fiable prevalece. El anclaje basado en rangos radar/BLE utiliza la población física y sus medidas, no una supuesta identidad deducida del conteo; mantiene traslado probable, vaciado de origen, rangos opuestos, rechazo de contradicciones y límite de 90 segundos.
- AP y radar pueden respaldar una trayectoria personal reciente compatible como referencia de confianza media, conservando el reloj y la fuente corporal históricos. Sin trayectoria previa mantiene proximidad baja del AP; múltiples candidatos, pérdida de soporte, AP contradictorios y GPS exterior preciso del mismo dispositivo no califican. No reconoce al cuerpo anónimo, crea detecciones ni añade votos físicos de Wi-Fi.
- La fuente principal de una ubicación recordada conserva su orden aunque cambie la evidencia de identidad actual, evitando presentar un teléfono como origen de una observación corporal anterior.

## 0.5.35 — Asociaciones ambiguas y respaldo espacial explicable

- No elige una identidad por proximidad temporal o nombre cuando varias trayectorias son compatibles con una presencia anónima. Conserva las personas, alternativas y cuerpo detectado, con incertidumbre de solapamiento; tracks visuales distintos siguen contando como visitantes independientes.
- Una identidad conocida solo a nivel de planta requiere compatibilidad temporal para atribuirle una habitación nueva. Un dato anterior puede solaparse con el cuerpo actual sin demostrar su identidad ni un individuo adicional exacto. No añade demoras ni cambia la continuidad de 90 segundos.
- Una detección radar que puede estar explicada enteramente por un animal no localiza al propietario de un dispositivo ni a una identidad de planta. Un cuerpo adicional sigue siendo utilizable; el refinamiento anónimo de planta a habitación conserva confianza media e incertidumbre de visitante, mientras el mismo objeto visual identificado permite una ubicación exacta.
- Conserva sensores corporales y radio vinculada compatibles como fuentes de apoyo espacial de una ubicación identificada, manteniendo primero la fuente corporal principal. No cambia los relojes de rostro/ubicación, la confianza ordinal o el conteo; GPS/AP siguen siendo hechos de dispositivo y estimaciones débiles, no reconocimiento corporal.

## 0.5.34 — Vigencia GPS y referencias radio débiles consistentes

- Una persona nativa derivada de un GPS configurado con el mismo propietario ya no duplica ni prolonga su evidencia doméstica. El tracker directo conserva precisión, reloj y caducidad; los demás trackers personales siguen disponibles y un dato perdido no prueba una salida. Tras restaurar, el origen de la persona se recalifica con su estado actual.
- Contrasta las series BLE recientes completas para referencias débiles, sin convertir dos lecturas favorables entre mediciones solapadas en otra ubicación. Una etiqueta radio fluctuante no borra una referencia aún respaldada por rangos; la pérdida de soporte, datos inválidos o caducidad la retiran sin prórroga. Conserva alternativas y reevalúa vencimientos mediante el temporizador existente.
- Presencia doméstica inferida mediante GPS o Wi-Fi permite una referencia BLE posible sin exigir un segundo voto de la persona nativa ni inventar un cuerpo. Mantiene prioridad corporal/facial inmediata, confianza baja, relojes originales y asociaciones de hasta 90 segundos sin nuevas opciones, polling o acciones físicas.

## 0.5.33 — Confianza geográfica separada y compatibilidad con Home Assistant 2026.10

- Distingue calidad geográfica del dispositivo y ubicación personal: una posición exterior admite confianza alta/media según precisión y reloj, mientras GPS doméstico sigue siendo contexto de baja confianza, nunca una habitación. Bandas de precisión configurables desde el formulario; calidad referida al instante de medición y desconocida tras caducar.
- Un tracker sin campos posicionales queda pendiente de medición, sin declarar una salida, fabricar coordenadas o degradar cobertura corporal. Restauración conserva relojes y recalifica cambios de configuración.
- Actualiza la validación nativa CI a Home Assistant 2026.10 y conserva contratos GPS, Wi-Fi/AP, identidad y actividad auxiliar independientes.

## 0.5.32 — GPS de dispositivos y actividad de área independiente del conteo

- Normaliza coordenadas GPS, precisión en metros, zona nativa y relojes del dispositivo. Un dato doméstico permite solo una estimación personal débil; coordenadas exteriores no trasladan ni borran un cuerpo identificado. Valores inválidos, caducidad, recepción atrasada y restauración conservan límites explícitos sin convertir GPS en una habitación.
- Expone actividad de luces y multimedia por área, con procedencia y dependencia, separada de personas, especies, conteos, reconocimiento y seguimiento físico. Varias señales débiles o derivadas de automatizaciones no crean votos corporales ni aumentan confianza por cantidad.
- Añade configuración gráfica para ambas familias, diagnósticos GPS sin coordenadas y pruebas de compatibilidad/privacidad. Conserva identidad/dispositivo/cuerpo separados y las ventanas de asociación existentes; no activa fuentes ni modifica dispositivos automáticamente.

## 0.5.31 — Referencias radio consistentes y coexistencia de estimaciones

- Exige que dos mediciones BLE recientes del receptor del área superen consistentemente las bandas de otros receptores físicos frescos. Lecturas solapadas no trasladan una referencia débil por el mero cambio de etiqueta del dispositivo; se mantiene el respaldo de un solo receptor cuando no existen competidores válidos.
- Un agregado anónimo de planta no borra una habitación posible ni renueva su reloj. Conserva la evidencia anónima y el intervalo de conteo cuando puede solaparse con una identidad doméstica; no identifica objetivos ni convierte radio en confirmación corporal.
- Permite la proximidad Wi-Fi vinculada como respaldo débil de una identidad doméstica cuando BLE no aporta una habitación elegible. Conserva alternativas y la prioridad del cuerpo identificado, sin ocupar áreas ni emitir detecciones por estos respaldos.

## 0.5.30 — Proximidad estimada mediante dispositivos Wi-Fi vinculados

- Conserva presencia doméstica inferida y una ubicación posible cerca del AP mapeado para un dispositivo Wi-Fi personal con propietario explícito, incluso sin Bermuda. La estimación es de confianza baja: no confirma una habitación, transporte del teléfono ni reconocimiento facial. Dispositivos sin propietario no crean personas; AP contradictorios conservan alternativas.
- Mantiene la prioridad de evidencia corporal identificada, las asociaciones Bluetooth más fuertes y la continuidad física de hasta 90 segundos con su reloj original. Al terminar esa evidencia, vuelve a la estimación disponible sin renovar el reloj espacial con paquetes repetidos.
- Las estimaciones Wi-Fi no elevan el mínimo corporal confirmado, no identifican detecciones anónimas, no generan avisos de detección ni aportan votos de control PTZ. Reutiliza campos, suscripciones y persistencia existentes sin nuevas opciones ni polling.

## 0.5.29 — Estabilidad temporal de conteos compuestos

- Corrige el inicio de la ventana de estabilidad de los contadores MTR combinados: una entrada antigua en cero o mantenida no hace que un conteo nuevo de varios objetivos parezca estable de inmediato. Conserva valores, áreas, máximos y relojes de medición; no elimina objetivos ni identifica ecos como personas o animales.
- Reevalúa la ventana existente de tres segundos mediante el temporizador del motor, sin polling ni esperar otro mensaje. Un conteo que persiste puede consolidarse; un pulso que termina antes retira su plazo. Publica solo cambios semánticos y no genera detecciones ni avisos por esta reevaluación.
- Mantiene las asociaciones de 90 segundos, el reconocimiento, las referencias BLE posibles y la independencia de cuerpos respaldados. No cambia configuración, zonas ni controles PTZ.

## 0.5.28 — Referencias de habitación sin confirmación corporal

- Conserva una habitación posible con confianza baja cuando la presencia doméstica, el área Bermuda configurada y mediciones Bluetooth recientes del receptor correspondiente aportan una referencia, pero no existe evidencia corporal admitida. No afirma reconocimiento ni transporte del teléfono, y no utiliza un AP Wi-Fi como ubicación personal.
- Exige mediciones distintas y recientes, vinculación del dispositivo y área no contradictoria. Una presencia corporal, datos inválidos, caducidad o reinicio retiran la referencia; los paquetes radio no renuevan su reloj espacial ni generan detecciones. Reutiliza la caducidad existente sin polling, entidades u opciones nuevas.
- Expone los hechos de ubicación y conexión de los dispositivos en la proyección pública desde la misma revisión canónica. Mantiene conteos, incertidumbre de identidad y ocupación corporal independientes: una habitación posible no aporta un mínimo físico ni votos de seguimiento PTZ.

## 0.5.27 — Trayectorias probables con evidencia corporal independiente

- Combina co-localización previa de un solo cuerpo, nuevos rangos radar, vaciado medido del mismo origen, tendencias Bluetooth de dos receptores y presencia en destino para inferir una ubicación probable aunque Bermuda conserve el área anterior del dispositivo. Mantiene esa área como dato independiente y no eleva la asociación a reconocimiento facial.
- Permite continuidad probable entre zonas consecutivas de un mismo observador después de un vaciado medido, conservando incertidumbre y población adicional. No identifica ranuras radar ni compara coordenadas de marcos distintos.
- Corrige llegadas sucesivas que reutilizaban la hora de la primera llegada: otra habitación requiere evidencia corporal posterior. Los paquetes radio, las oscilaciones y los contadores mantenidos no renuevan una llegada ni promueven una asociación débil indefinidamente.
- Prioriza una ubicación corporal identificada vigente frente a un agregado anónimo incompatible; conserva el contrato de trayectorias visuales más recientes. Mantiene el máximo de 90 segundos, la caducidad sin polling, el retiro conservador tras contradicción y el requisito de nueva co-localización después de reiniciar, sin entidades u opciones nuevas.

## 0.5.26 — Conteo prudente de alcances radar solapados

- Un positivo agregado mantenido en una habitación y otro de alcance de planta compatible pueden describir la misma población, aunque sus relojes originales difieran. La antigüedad distinta no demuestra cuerpos independientes.
- Conserva todas las señales, ubicaciones, relojes y límites superiores; expresa el solapamiento como intervalo sin borrar positivos ni asignarles identidad. No impone un máximo fijo de presencias.
- Mantiene la independencia de áreas incompatibles, plantas distintas y tracks visuales distintos. No transforma ecos radar ni una foto histórica en reconocimiento o ausencia.
- Reutiliza la agregación existente, sin entidades, opciones o temporizadores nuevos. No cambia el anclaje de 90 segundos ni afirma resolver traslados sin evidencia corporal suficiente.

## 0.5.25 — Corroboración temporal entre radar y Bluetooth

- Integra telemetría radar reciente en traslados ya respaldados por un anclaje corporal y tendencias Bluetooth. Un contador que sigue positivo puede conservar su reloj original sin ignorar evidencia escalar reciente de ese mismo sensor.
- Exige una sola población/área no ambigua y cambios escalares consistentes. X/Y/rango necesitan velocidad medida en el mismo episodio y ranura; el canal de distancia de movimiento conserva su semántica propia. Rechaza picos aislados, series interrumpidas, unidades inválidas, tiempos futuros y ranuras o áreas múltiples; no compara marcos espaciales distintos ni convierte ruido o datos ausentes en ausencia.
- Mantiene confianza probable, reconocimiento y conteos originales. La llegada conserva su ventana fija de 90 segundos, sin renovación por coordenadas repetidas; pérdida de la entrada física, vaciado, contradicción identificada o reinicio retiran la inferencia conforme al contrato existente.
- Expone fuente, canal, marco local, ranura y reloj del soporte empleado en los diagnósticos de asociación. La telemetría sola no crea identidades, cuerpos, detecciones ni avisos; sin un traslado radio pendiente no provoca resolución de presencia por cada muestra.
- Reutiliza canales y configuración existentes, sin nuevas entidades, opciones, consultas o control de cámaras. No presenta las regresiones ni reconstrucciones parciales como calibración o aceptación física completa.

## 0.5.24 — Continuidad prudente ante huecos de ubicación radio

- Conserva temporalmente una ubicación previamente corroborada cuando desaparece el área radio del dispositivo y las fuentes corporales originales siguen respaldándola. La muestra ausente no se interpreta por sí sola como traslado o abandono.
- Mantiene el reloj original y el límite de 90 segundos. Un positivo anónimo, sin área radio disponible, no renueva esa ubicación. Conserva el contrato existente de corroboración cuando vuelve la señal radio.
- Rechaza soporte perdido, débil, de otro objetivo o con tiempos futuros. Conserva negativos válidos, incertidumbre de identidad, visitantes y conteos independientes; no restaura asociaciones por una ubicación histórica sola.
- Reutiliza el resolvedor común sin nuevas entidades, consultas, opciones ni cambios en reconocimiento, imágenes o control PTZ. La continuidad de traslados con anclaje mantiene su contrato independiente.

## 0.5.23 — Continuidad de una llegada corroborada

- Separa la vigencia del anclaje que permite iniciar un traslado de la ventana de una llegada ya corroborada por radio y presencia corporal. La caducidad del origen no borra inmediatamente un destino que acaba de ser validado.
- Conserva una única ventana de 90 segundos desde la aceptación corporal de esa llegada. No se renueva por cambios repetidos de distancia, atributos o receptores, no habilita traslados nuevos con el anclaje caducado y mantiene los relojes originales de reconocimiento y ubicación.
- Exige señal reciente y válida en destino y apoyo corporal actual. Un cambio de área del dispositivo, un vaciado medido, pérdida de señal o evidencia corporal identificada contradictoria retira la inferencia; un reinicio no restaura la asociación como actual.
- Expone por separado aceptación y vencimiento de llegada en diagnósticos. Conserva confianza probable, conteos independientes, PTZ y configuración, sin nuevas consultas, avisos ni sensores.

## 0.5.22 — Conteo coherente con una asociación temporal probable

- Evita contar dos veces la población agregada que respalda una asociación temporal entre dispositivo y persona. La incertidumbre de identidad no añade por sí sola otro individuo a esa misma lectura de ocupación.
- Conserva la confianza probable de la asociación, sus relojes y los positivos retenidos de otras áreas. Un contador con población adicional mantiene sus ocupantes posibles; objetivos visuales distintos y agregados que no respaldaron la asociación siguen independientes.
- No altera reconocimiento, imágenes, admisión de detecciones, configuración, telemetría, límites de continuidad ni control PTZ. La corrección reutiliza el resolvedor compartido, sin nuevos sensores, acciones o consultas.

## 0.5.21 — Telemetría radar con relojes y presupuesto acotados

- Las fuentes físicas de ocupación/conteo pueden incluir canales opcionales de coordenadas, rango y velocidad mediante formularios nativos. Conserva las entradas originales y no requiere otra integración ni entidades nuevas.
- Mantiene unidad, reloj de medición y recepción, ranura local y marco del sensor por canal. No inventa fotogramas sincronizados, identidades persistentes por número de objetivo ni ubicaciones globales a partir de coordenadas locales; cero, desconocido y desconexión permanecen distintos.
- La telemetría no suma presencias, sustituye reconocimiento ni renueva el conteo original. Una coordenada ausente o defectuosa no retira una detección válida del mismo radar; la pérdida de la entrada física conserva su tratamiento de disponibilidad.
- Series acotadas por tiempo/cantidad, con presupuesto global compartido con BLE, deduplicación y restauración sin renovar muestras. Renombres conservan vínculos estables de conteo, zonas y telemetría.
- Expone resúmenes radar en diagnósticos y consulta de snapshot; las muestras completas son opcionales y no se publican como atributos de presencia de alta frecuencia. Mantiene asociación Bluetooth, plazos, avisos y control PTZ.

## 0.5.20 — Incorporación asistida de fuentes

- Amplía Descubrimiento y exclusiones con revisión, incorporación explícita, ignorar, recuperar y revisar después. Abre formularios prellenados sin JSON; revisar o cancelar no añade fuentes incompletas, y los cambios se aplican únicamente al guardar.
- Sugiere trackers Wi-Fi con capacidad de conexión verificada y distancias Bermuda por receptor. Conserva vínculos explícitos de dispositivo, propietario y receptor cuando son inequívocos; no infiere propietarios por nombres ni convierte AP, área administrativa o último lugar visto en ubicación corporal.
- Muestra canales relacionados sin incorporarlos como un bloque ni contarlos como votos independientes. Las fuentes ignoradas conservan su vínculo estable ante renombres/reinicios, y recuperarlas no las activa. Mantiene las fuentes explícitas, deshabilitadas y exclusiones anti-realimentación existentes.
- Añade un aviso opcional agrupado dentro de Home Assistant, enlazado a la configuración, solo para candidatos nuevos: no hay avalancha por el inventario inicial ni repetición por estados, renombres o reinicios. Se actualiza o cierra al resolver los candidatos; no envía avisos al teléfono ni utiliza Repairs para fuentes opcionales.
- Un candidato que aparezca antes de su primer estado útil puede revisarse cuando estén disponibles sus metadatos. Utiliza suscripciones temporales concretas, sin listener global, polling o recargas del motor por trackers nuevos. Conserva reconciliación de entradas configuradas y descubrimiento automático de familias inequívocas anteriores.
- Conserva fusión, reconocimiento, imágenes, plazos y control PTZ. GPS, tecnologías desconocidas y entidades del motor no se anuncian como nuevas fuentes Wi-Fi; los avisos se suprimen en modo comparación.

## 0.5.19 — Asociación temporal de dispositivo y presencia

- Conserva una co-localización corporal aceptada y reciente con un dispositivo Bluetooth vinculado explícitamente. Combina cambios coherentes de distancia entre receptores y evidencia física, sin trasladar a la persona por un salto de área o por la propiedad del teléfono.
- Permite una habitación probable pese a una detección anónima retenida en origen. Si existe una referencia de ambos receptores, un cero físico válido en origen puede respaldar un destino solo Bluetooth. Si falta la referencia del receptor de destino, exige recepción de llegada coherente y detección corporal allí.
- Mantiene prioridad de la evidencia corporal identificada activa, incertidumbre de visitantes y conteos por observador. La asociación es de confianza media, no certeza facial ni probabilidad calibrada; no borra detecciones activas por su edad.
- Conserva el límite original de 90 segundos, caducidad de las mediciones, unidades y relojes. No renueva el vínculo por atributos repetidos; una señal inválida o caída retira la inferencia. Tras un reinicio exige nueva co-localización, sin restaurar un vínculo antiguo como actual.
- Expone ancla, destino, fuentes y vencimiento en la consulta de snapshot y diagnósticos. No incorpora polling, nuevos avisos, acciones físicas ni cambios de control PTZ. Las fuentes de señal por sí solas siguen sin crear presencias.

## 0.5.18 — Evidencia de vaciado y ubicación histórica separada

- Conserva conteos cero medidos de detectores físicos hasta el resolvedor. Un detector operativo puede retirar la continuidad del punto que él mismo respaldaba, sin afirmar que toda la habitación o la casa estén vacías.
- Mantiene la identidad y el alcance doméstico respaldados, y separa la última ubicación conocida de la ubicación actual. Publica el motivo y las fuentes del vaciado; los metadatos históricos en memoria conservan la ventana de 90 segundos sin renovar su reloj.
- No interpreta como vaciado una desconexión, datos antiguos/futuros, el fin de un evento visual o los ceros sintetizados al resolver zonas de radar solapadas. Conserva detecciones físicas independientes, visitantes y animales sin adjudicarlos al propietario.
- Rechaza conteos negativos, fraccionarios o no finitos en lugar de truncarlos o convertirlos en cero. Conserva el comportamiento de conteos enteros válidos.
- Mantiene reconocimiento, imágenes, fuentes Wi-Fi/BLE y control PTZ. Un cambio de área Bluetooth no demuestra por sí solo traslado de la persona; la inferencia temporal de teléfono transportado/separado sigue pendiente.

## 0.5.17 — Dispositivos Wi-Fi y conexión a puntos de acceso

- Añade una fuente Wi-Fi configurable desde los formularios nativos, con dispositivo estable, propietario opcional, atributo de AP explícito y mapa opcional de puntos de acceso a áreas.
- Conserva conexión y cambios de AP aunque el tracker siga en `home`, sin confundir el área del AP con la habitación del dispositivo o de su propietario. Wi-Fi por sí solo no crea personas, ocupación de área, detecciones ni avisos.
- Separa relojes de estado, cambio de atributo y recepción; descarta duplicados, ruido de atributos y mensajes anteriores al último estado aceptado. La restauración no renueva el AP y valida los vínculos configurados.
- Retira el respaldo del dispositivo al desconectarse o quedar desconocido sin degradar cobertura ni invalidar evidencia corporal independiente. Rechaza interpretar trackers GPS/Bluetooth como Wi-Fi y oculta el AP en diagnósticos descargables.
- Mantiene fuentes anteriores, configuración, reconocimiento, plazos y control PTZ. No incorpora todavía alertas de dispositivos nuevos, asociación temporal de teléfono transportado/separado ni posicionamiento interior por AP.

## 0.5.16 — Asociación de cuerpos y cobertura visual conjunta

- Conserva la cámara y cobertura originales al resolver eventos para presencia, incluso después de restaurar el estado.
- Limita la asociación de una identidad por observador y conserva un objeto anónimo distinto de otro objeto reconocido en la misma cámara. La coincidencia de habitación no prueba identidad ni elimina posibles visitantes.
- Representa como intervalo las detecciones de la misma clase en una habitación compartida entre cámaras; mantiene los objetivos y sus imágenes, y conserva los límites inferiores de varios cuerpos en una misma cámara y los conteos físicos corroborantes.
- Evita sumar una identidad conocida solo a alcance doméstico como otro cuerpo independiente exacto. Los objetos estacionarios activos no se convierten en duplicados únicamente por la edad de su último frame.
- Mantiene configuración, reconocimiento, ciclos de vida, fuentes de señal BLE, plazos y control PTZ. No añade todavía incorporación asistida de trackers Wi-Fi ni asociación temporal de teléfono transportado/separado.

## 0.5.15 — Series BLE por dispositivo y receptor

- Añade fuentes de señal BLE configurables desde los menús nativos: RSSI, distancia filtrada y distancia sin filtrar, con asociación explícita de dispositivo/receptor y unidad original.
- Conserva cambios de medición, reloj de estado y recepción, calidad del dato y series acotadas por tiempo, cantidad y presupuesto global; restaura sin renovar datos antiguos y expone truncamiento.
- Permite consultar resúmenes o muestras mediante la acción de snapshot; las señales no crean personas, no asignan habitación al propietario y no publican atributos de alta frecuencia en las entidades de presencia.
- Evita notificar snapshots idénticos al coordinador por actualizaciones sin cambios de presencia. Conserva detecciones, plazos, configuración anterior y control PTZ.
- La variación radioeléctrica no se interpreta como movimiento físico. Esta versión prepara evidencia temporal; no incorpora todavía asociación de teléfono transportado/separado ni trilateración.

## 0.5.14 — Respaldo visual de áreas con identidad reconocida

- Conserva la procedencia visual y la confianza espacial de un área sostenida por una persona reconocida, aunque no haya una población anónima adicional en esa habitación.
- Los consumidores de control pueden comparar ese respaldo con otras familias de sensores sin perderlo durante la proyección común.
- Deduplica canales de una misma identidad, sin añadir personas al conteo ni convertir dispositivos, continuidad o ubicaciones superadas en ocupación actual.
- No modifica plazos, telemetría PTZ, imágenes históricas ni configuración requerida.

## 0.5.13 — Corroboración multifuente y tránsito animal

- Conserva como intervalo la posible asociación entre un animal observado y un radar anónimo reciente de una habitación contigua, sin asignar especie o identidad al radar ni descartar sus mediciones.
- Mantiene independencia de las particiones de un mismo radar, personas clasificadas, otras plantas y observaciones sin trayectoria compatible.
- Expone confianza espacial y familias independientes por área actual para que los consumidores comparen corroboración, en lugar de elegir únicamente por la última actualización.
- Conserva respaldo de sensores consumidos al deduplicar una población; canales visuales derivados, dependencia explícita, contexto débil y teléfonos sin asociación actual no multiplican la confianza.
- Mantiene los plazos existentes, el descubrimiento, los positivos de Frigate, imágenes y resultados destinados a avisos; no añade lectores, timers ni dependencias.

## 0.5.12 — Prioridad temporal y poblaciones solapadas

- Evita que una observación anterior retroceda una ubicación personal más reciente; el reconocimiento tardío puede refinar identidad sin trasladar retrospectivamente al individuo.
- Conserva a alcance de planta una inferencia visual antigua y menos precisa que contradice una ubicación reciente de una habitación contigua, sin borrar la detección ni cambiar su imagen histórica.
- Representa con intervalos la posible superposición entre continuidad personal, poblaciones anónimas y observaciones de tránsito de áreas contiguas.
- Conserva límites inferiores respaldados por objetos visuales distintos y por particiones de un mismo radar; mantiene visitantes posibles, especies y ocupación actual separada de identidad.
- No requiere cambios de configuración y conserva los plazos existentes, la restauración y los resultados de detección destinados a avisos.

## 0.5.11 — Ocupación independiente de la identidad

- Conserva evidencia activa de ocupación de área aunque termine un evento visual más reciente o se absorba durante la correlación de personas.
- Expone sus bounds, fuentes y hora por separado de la ubicación personal, sin renovar identidad, retrofechar trayectorias ni sumar ocupantes artificiales.
- Los consumidores de áreas actuales mantienen su objetivo mientras exista ocupación confirmada; el vaciado, la indisponibilidad y la expiración configurada retiran esa evidencia.
- Reconstruye la ocupación desde la evidencia persistida después de reiniciar, sin nuevos timers, suscripciones ni cambios de configuración requeridos.

## 0.5.10 — Corroboración de ocupación actual

- Actualiza una ubicación continuada cuando evidencia física activa de la misma área respalda su población, conservando la hora y fuentes de esa evidencia.
- Evita que los consumidores de control interpreten esa corroboración como ausencia; la continuidad sin evidencia sigue sin constituir ocupación actual.
- No eleva la confianza de identidad ni sustituye reconocimiento directo; evidencia antigua, posible, insuficiente o compatible con un animal no confirma indiscriminadamente a los ocupantes.

## 0.5.9 — Contexto histórico de capturas

- Conserva las zonas observadas para el fotograma de una captura cuando llegan actualizaciones posteriores del objeto, sin atribuirle las zonas del nuevo frame.
- Restaura ese contexto acotado tras reiniciar; la pérdida de historial antiguo por límites de memoria no borra por sí sola una ubicación de imagen ya demostrada.
- Mantiene el refinamiento por intervalos PTZ medidos y permite corregir una imagen cuando nueva evidencia histórica contradice su geometría original.

## 0.5.8 — Geometría PTZ medida

- Permite configurar una entidad de intervalos PTZ medidos y refinar la ubicación de un fotograma entre lecturas físicas compatibles, incluso antes de finalizar el estado lógico de transición.
- Conserva tiempo e imagen del hecho al recibir confirmaciones posteriores; no extrapola intervalos ni usa posiciones solicitadas como evidencia.
- Expone recuento y antigüedad de ubicaciones actuales por separado de la continuidad, para consumidores de control de cámaras.

## 0.5.7 — Continuidad de ubicación

- Actualiza una ubicación conservada cuando cesa su evidencia anterior y una nueva detección física coincide temporalmente con un dispositivo registrado.
- Reduce a 90 segundos la continuidad máxima de la ubicación anterior cuando no aparece evidencia suficiente para trasladarla.

## 0.5.6 — Recuento multizona coherente

- Retira recuentos anteriores al cambiar entre zonas, solapamientos y objetivos fuera de zonas en radares MTR, evitando sumar evidencia obsoleta.
- Descarta mensajes duplicados o atrasados por canal sin alterar la calibración ni las mediciones de ubicación.

## 0.5.5 — Catálogo facial manual

- Actualiza el catálogo únicamente bajo solicitud manual, sin consultas al iniciar ni por MQTT; el descubrimiento de identidades por reconocimiento continúa independiente.
- Informa errores de actualización y conexión sin guardar, conserva los datos anteriores y excluye la carpeta de entrenamiento de los nombres de personas.

## 0.5.4 — Ciclo de vida y memoria

- Revierte suscripciones MQTT parciales cuando falla la carga y cancela las pendientes al descargar la integración.
- Conserva únicamente revisiones de detección asociadas a evidencia aún retenida, evitando crecimiento indefinido de ese historial.

## 0.5.3 — Ciclo de vida del catálogo facial

- Reutiliza la sesión HTTP del catálogo sin cerrar recursos gestionados por Home Assistant.
- Cancela las consultas pendientes al detener o recargar la integración, sin retrasar el inicio ni añadir consultas periódicas.

## 0.5.2 — Contexto temporal de capturas

- Utiliza la hora propia de la captura de Frigate cuando está disponible,
  separándola de la hora del seguimiento del objeto.
- Evita asignar a una captura anterior las zonas observadas en un fotograma
  posterior; conserva la ubicación indeterminada si falta contexto histórico.

## 0.5.1 — Recuento de evidencia superpuesta

- Evita afirmar ocupantes adicionales cuando un sensor anónimo podría estar
  observando una persona o un animal ya detectado.
- Conserva la evidencia y muestra un intervalo cuando aún es posible otro
  ocupante, sin cambiar la clasificación ni la ubicación confirmadas.

## 0.5.0 — Configuración guiada y descubrimiento de rostros

- Añade formularios nativos para áreas, identidades, cámaras y fuentes,
  conservando la configuración existente y el JSON avanzado opcional.
- Crea registros de identidad al primer reconocimiento Frigate aceptado,
  sin duplicados y con persistencia entre reinicios.
- Permite consultar opcionalmente el catálogo facial al iniciar o por eventos
  MQTT, sin consultas periódicas ni convertir el catálogo en presencia.

## 0.4.11 — Diagnóstico y ciclo de vida de medios

- Conserva indicadores de retención y movimiento de eventos Frigate para diagnóstico.
- Distingue imágenes temporales, medios retenidos y referencias no disponibles,
  sin cambiar la aceptación ni la clasificación de las detecciones.
- Unifica los enlaces visuales de eventos y registros, y conserva la foto histórica
  anterior cuando una detección nueva termina sin captura retenida.

## 0.4.10 — Alias de cámaras de reproducción

- Reconoce los identificadores temporales de Frigate Replay como alias de la
  cámara configurada correspondiente.
- Reutiliza geometría, zonas, disponibilidad y políticas de admisión sin crear
  configuración ni entidades duplicadas.
- Conserva el identificador de origen para imágenes, clips y diagnóstico.

## 0.4.9 — Admisión espacial y replay reproducible

- Añade una política opcional para admitir eventos de cámara únicamente cuando
  una zona actual configurada demuestra que pertenecen al área vigilada.
- Finaliza la evidencia admitida cuando el objetivo abandona esas zonas e
  ignora reconocimientos aislados que no tienen un evento visual admitido.
- Incorpora escenarios de replay deterministas con evidencia sincronizada de
  varias fuentes y conserva las clasificaciones nativas de animales.

## 0.4.8 — Vencimiento autónomo de continuidad

- Programa el vencimiento de ubicaciones conservadas por continuidad aunque
  no se produzcan nuevos eventos de sensores.
- Reevalúa únicamente la continuidad vencida y mantiene intacta la evidencia
  activa e independiente.

## 0.4.7 — Evidencia visual por detección

- Conserva la imagen de cada detección aunque todavía no exista una identidad.
- Proyecta imágenes de presencias anónimas y animales únicamente desde su
  propio evento, evitando asociaciones visuales entre detecciones diferentes.
- Mantiene la evidencia visual al restaurar el estado después de un reinicio.

## 0.4.6 — Proyección autocontenida para presentación

- Expone en cada presencia el método y el instante de identidad ya resueltos.
- Incluye una URL autenticada de imagen junto con sus metadatos históricos.
- Permite que tarjetas y otros consumidores presenten el resultado común sin
  volver a consultar ni correlacionar fuentes de detección.

## 0.4.5 — Acciones visuales por detección

- Conserva el origen genérico de una imagen junto con sus demás metadatos.
- Proyecta, cuando la fuente lo permite, un enlace autenticado al clip del
  mismo evento sin exigir que el consumidor conozca la convención del origen.
- Mantiene compatibilidad al restaurar referencias visuales guardadas por
  versiones anteriores.

## 0.4.4 — Resultados de detección autocontenidos

- Incluye método y puntuación de identidad, fuentes contribuyentes e imagen del
  propio evento en cada resultado de detección.
- Proyecta referencias visuales compatibles a una ruta autenticada consumible
  sin exponer detalles de almacenamiento a la capa de presentación.
- Mantiene separados los instantes de detección, reconocimiento, ubicación e
  imagen durante las revisiones de un mismo evento.

## 0.4.3 — Salud de infraestructura configurable

- Añade fuentes de salud que reflejan la disponibilidad de infraestructura sin
  crear observaciones de presencia.
- Permite declarar estados saludables o estados de fallo para distintos
  contratos de conectividad.
- Valida una entidad por fuente de salud para evitar recuperaciones parciales
  ambiguas.

## 0.4.2 — Evidencia de dispositivos y salud de cobertura

- Distingue la ausencia de un objetivo rastreado de la pérdida de una fuente
  de cobertura, con una política configurable por fuente.
- Mantiene separadas la ubicación de un dispositivo y la ubicación demostrada
  de su propietario; el dispositivo por sí solo respalda únicamente alcance
  doméstico.
- Conserva la clasificación nativa de animales en el snapshot activo y retira
  la presencia cuando finaliza su evidencia directa.
- Impide que un snapshot anterior cree presencia actual sin ninguna evidencia
  vigente.

## 0.4.1 — Aislamiento de cámaras degradadas

- Permite declarar entidades de disponibilidad por cámara sin acoplarlas al
  transporte o fabricante del dispositivo.
- Retira la evidencia activa de una cámara cuando su canal configurado deja de
  estar disponible y expone la degradación sin afectar otras fuentes.
- Ignora nuevos eventos visuales de la cámara degradada hasta observar su
  recuperación; conserva de forma independiente la última imagen confirmada.
- Mantiene degradadas las fuentes compuestas hasta que todos sus canales
  requeridos vuelven a estar disponibles.
- Resuelve renombres de las entidades de disponibilidad mediante identificadores
  estables del registro de Home Assistant.

## 0.4.0 — Contratos públicos estables

- Promueve las proyecciones aceptadas de presencia y registros por identidad a
  identificadores internos estables sin perder la configuración existente del
  registro de entidades.
- Consolida la cobertura en una sola entidad canónica y elimina la proyección
  duplicada utilizada durante la comparación.
- Mantiene separados ubicación actual, identidad, confianza e imagen histórica
  antes de conectar consumidores operativos.

## 0.3.3 — Proyección de ubicación mantenible

- Retira la proyección candidata basada en nombres libres de ubicación del
  dominio `device_tracker`, deprecada por Home Assistant.
- Mantiene el registro por identidad como contrato canónico para ubicaciones
  interiores y elimina de forma soportada las entidades candidatas obsoletas.
- No modifica trackers heredados ni consumidores existentes durante la
  migración controlada.

## 0.3.2 — Imágenes de eventos accesibles

- Expone las referencias de instantáneas de eventos mediante la ruta
  autenticada proporcionada por la integración de Frigate.
- Mantiene la última imagen confirmada aunque cambie la ubicación o deje de
  existir una hipótesis activa para la identidad.
- Conserva la referencia original y sus metadatos para no confundir la imagen
  histórica con evidencia espacial actual.

## 0.3.1 — Contrato uniforme sin ubicación

- Mantiene el mismo conjunto de atributos en las proyecciones por identidad
  cuando todavía no existe una hipótesis activa.
- Expresa explícitamente como desconocidas las confianzas de identidad y
  ubicación, sin convertir la falta de evidencia en ausencia.

## 0.3.0 — Proyecciones públicas candidatas

- Añade proyecciones deshabilitadas por defecto para presencia general,
  cobertura, trackers por identidad y registros atómicos por identidad.
- Conserva por separado metadatos de identidad, ubicación e imagen en todas
  las proyecciones derivadas de una misma revisión.
- Propaga la clasificación nativa de personas y animales sin perder especies
  conocidas durante la resolución.
- Mantiene las nuevas entidades sin efectos externos: no publican MQTT, no
  llaman servicios y no sustituyen consumidores existentes automáticamente.

## 0.2.5 — Prevención de realimentación indirecta

- Permite excluir fuentes concretas o prefijos de trackers al adaptar entidades
  `person` como evidencia de alcance doméstico.
- Retira la observación anterior cuando la entidad `person` selecciona un
  tracker calculado que no debe volver a entrar al motor.
- Valida los filtros de fuentes como parte del contrato de configuración.

## 0.2.4 — Limpieza de cobertura retirada

- Descarta durante la restauración las fuentes indisponibles que ya no forman
  parte de la configuración efectiva.
- Evita que una fuente retirada deliberadamente quede marcada para siempre
  como cobertura degradada después de una actualización.
- Conserva el estado indisponible únicamente para fuentes que siguen
  configuradas y, por tanto, continúan siendo cobertura esperada.

## 0.2.3 — Descubrimiento por dispositivo

- Evita que los canales auxiliares de un dispositivo ya configurado de forma
  explícita se activen otra vez como fuentes independientes mediante el
  descubrimiento automático.
- Evita revisiones redundantes cuando los canales auxiliares de un dispositivo
  cambian sin modificar el resultado de presencia.
- Añade una regresión para conservar una sola representación canónica por
  dispositivo explícitamente modelado.

## 0.2.2 — Actualizaciones multidimensionales atómicas

- Aplica en una sola operación las dimensiones aceptadas de una observación,
  evitando estados intermedios inválidos al finalizar contadores y sensores
  binarios (`count=0` junto con ciclo de vida finalizado).
- Añade una regresión que reproduce el fallo observado durante el arranque de
  Home Assistant.

## 0.2.1 — Correcciones de comparación

- Refina una presencia genérica `person.home` con la habitación del dispositivo
  registrado sin permitir que el dispositivo sobrescriba evidencia espacial de
  cámara, radar u otra fuente directa.
- Expone los identificadores exactos de las fuentes indisponibles en el
  snapshot y en el diagnóstico de cobertura.
- Usa `last_changed` para la semántica de entidades cuyo adaptador consume el
  estado, evitando revisiones nuevas por cambios exclusivos de atributos.

## 0.2.0 — Candidata de comparación

- Añade la integración de Home Assistant con config entry, opciones y descarga
  limpia.
- Adapta Frigate, contexto PTZ, Bermuda, radares, contadores y MTR al contrato
  normalizado v1.
- Conserva por separado tiempo de detección, reconocimiento, ubicación y
  procesamiento.
- Publica únicamente entidades diagnósticas, eventos propios y consultas con
  respuesta; no actúa sobre cámaras, trackers ni notificaciones.
- Persiste evidencia acotada e imágenes identificadas, con revisiones
  monotónicas y recuperación tras reinicio.
- Mantiene zonas MTR solapadas como ubicación ambigua y limita la población por
  el total físico del radar.
- Añade validación de paquete, matriz de regresión y procedimiento de
  comparación/reversión.

Esta versión está destinada al modo de comparación y no sustituye consumidores
existentes de forma automática.
