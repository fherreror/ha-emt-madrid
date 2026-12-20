# EMT Madrid para Home Assistant

Consulta la espera de los dos próximos autobuses por línea y recibe incidencias de las líneas que sigues. Integración comunitaria para EMT Madrid MobilityLabs. Requiere una cuenta activada en MobilityLabs y Home Assistant 2025.10 o posterior.

## Instalación desde HACS

En HACS, abre **Repositorios personalizados**, añade `https://github.com/fherreror/ha-emt-madrid` como **Integración**, descarga **EMT Madrid** y reinicia Home Assistant.

El componente usa el dominio `emt_madrid`. Si tienes otra integración con ese dominio, guarda una copia de tu configuración y retira su plataforma YAML antes de instalar esta. Las antiguas entidades requieren reasignación en paneles y automatizaciones. La instalación nueva se configura enteramente desde la interfaz.

## Configuración desde la interfaz

### Conectar la cuenta

En **Ajustes → Dispositivos y servicios → Añadir integración**, busca **EMT Madrid**. Introduce el correo y la contraseña de tu cuenta activada de [EMT MobilityLabs](https://mobilitylabs.emtmadrid.es/). Al terminar verás una entrada con tu correo. Desde ella puedes gestionar varias paradas.

### Añadir una parada y elegir sus sensores

1. Abre la entrada de EMT Madrid y pulsa **Configurar → Añadir parada**.
2. En **Buscar línea**, elige una línea que pase por la zona, por ejemplo, el **27**.
3. En **Dirección a**, elige el destino final del sentido en el que viajas, por ejemplo, **Plaza de Castilla**.
4. En **Número y nombre**, selecciona tu parada. Aparecen en el orden del recorrido. Usa el número para distinguir dos paradas con el mismo nombre.
5. En **Líneas que quieres seguir**, marca una o varias líneas y guarda la selección. Se ofrecen todas las líneas que EMT asocia a ese número de parada. Puedes desmarcar la línea con la que empezaste la búsqueda.

Por ejemplo, si buscas por el **27** y en la parada elegida aparecen **19**, **27** y **45**, puedes marcar solo **19** y **27**. Home Assistant crea dos sensores de llegadas. Abre uno para consultar los minutos hasta el primer autobús y el atributo `next_bus` para el segundo. La selección también determina las líneas incluidas en los avisos de incidencias.

### Modificar la selección

- **Configurar → Cambiar líneas de una parada** permite marcar y desmarcar líneas de una parada guardada.
- Para añadir el trayecto de vuelta, vuelve a **Añadir parada**, elige el otro destino y selecciona la parada en la que subirás. Si eliges un número que ya tenías guardado, se abre la selección de esa misma parada.
- **Configurar → Eliminar parada** retira sus sensores. Una línea sigue contando para los avisos si también la sigues en otra parada.

El sensor de incidencias y la entidad de evento se crean con la cuenta. Para recibir los avisos en tu teléfono, sigue el apartado [Notificaciones en el móvil](#notificaciones-en-el-móvil).

## Entidades y actualizaciones

- **Bus por línea y parada**. El estado muestra los minutos hasta el primer autobús. El atributo `next_bus` contiene los minutos hasta el segundo. Los atributos incluyen destino, distancia en metros e identificador del primer vehículo cuando EMT los proporciona. Sin estimación el estado es desconocido. Una incidencia técnica deja el sensor no disponible. El indicador `estimate_is_lower_bound` señala el valor especial de EMT que expresa más de 45 minutos (90 en líneas nocturnas).
- **Incidencias vigentes**. Número de avisos activos para las líneas seguidas. El atributo `incidents` incluye el detalle y el enlace oficial. Los avisos futuros empiezan a contar cuando llega su fecha de inicio, en la siguiente actualización.
- **Cambios en incidencias**. Entidad de evento y evento de Home Assistant `emt_madrid_incident` con `change` (`new`, `updated`, `ended`), `id`, `title`, `description`, `monitored_lines`, `lines`, `url`, `start`, `end`, `status` y `entry_id`. La URL puede apuntar a una web o directamente a un PDF. Las incidencias son por línea y pueden afectar a otras paradas de su recorrido.

Las llegadas se consultan cada minuto con una petición por parada y una sesión compartida por cuenta. El RSS se consulta por separado cada cinco minutos si hay líneas seleccionadas. La primera sincronización establece una referencia sin emitir avisos antiguos. Los reinicios conservan esa referencia. Al cambiar las líneas seguidas se establece una nueva referencia. Una consulta fallida deja el sensor correspondiente no disponible hasta que se recupere.

## Notificaciones en el móvil

En **Ajustes → Automatizaciones y escenas → Planos → Importar plano** pega esta URL:

```text
https://github.com/fherreror/ha-emt-madrid/blob/main/blueprints/automation/emt_madrid/incident_notification.yaml
```

Crea una automatización desde el plano y elige tu móvil registrado en la aplicación oficial de Home Assistant. Recibirás los avisos nuevos, incluidos los programados. Toca la notificación para abrir el enlace cuando EMT lo publique. También puedes usar el evento en tus propias automatizaciones y filtrar por línea o cuenta.

## Si EMT falla

Home Assistant reintenta el arranque ante fallos temporales. Si EMT rechaza expresamente las credenciales, abre la reparación para introducir la contraseña. Una respuesta de cuota suspende temporalmente las peticiones del cliente. Desde el menú de la entrada puedes recargarla y descargar diagnósticos sin datos de acceso.

## Fuentes

- [Documentación de la API de EMT Madrid](https://apidocs.emtmadrid.es/)
- [RSS oficial de incidencias](https://servicios.emtmadrid.es:8443/rss/emtrss.xml)

## Cuenta, dispositivos y alcance

En el menú de la entrada, **Reconfigurar** permite cambiar la contraseña de la misma cuenta. Las paradas, los identificadores de entidad y los nombres personalizados se conservan. Si EMT rechaza la contraseña, Home Assistant también ofrece una reparación.

Cada parada configurada agrupa sus sensores por línea. El dispositivo de servicio **EMT Madrid** reúne el contador de incidencias y el evento. Al quitar una parada se retiran sus sensores y su dispositivo. La integración cubre los autobuses urbanos de EMT Madrid. Metro, Cercanías y autobuses interurbanos utilizan otros servicios.

Las estimaciones pueden faltar al final del servicio o cuando EMT carece de datos del vehículo. Una incidencia puede afectar a una línea en otro tramo del recorrido. Las automatizaciones pueden usar las líneas seleccionadas, el título y el enlace oficial para decidir si te interesa el aviso.

## Desinstalación

En **Ajustes → Dispositivos y servicios → EMT Madrid**, abre el menú de la cuenta y selecciona **Eliminar**. Esto elimina sus entidades y el registro local de incidencias conocidas. Si creaste una automatización desde el plano de notificaciones, puedes eliminarla en **Automatizaciones y escenas**. Para retirar los archivos del componente, desinstálalo desde HACS y reinicia Home Assistant.
