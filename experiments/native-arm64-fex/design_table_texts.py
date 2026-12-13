"""Texts of the Excel design tables, in the interface languages of SOLIDWORKS (keys of launch.SW_LOCALES)."""

KEYS = ("table", "parameters", "hint", "add", "parameter", "value", "save_first", "applied", "updated", "problems",
        "choose", "locked", "missing", "number", "state", "rejected", "unsupported", "unreadable", "undo", "drawing")

TEXTS = {
    "english": (
        "Design Table", "Parameters",
        "Put any character in column A and save: the parameter becomes a column of the table.",
        "Add", "Parameter", "Value now",
        "Save the model first: its design table is an Excel workbook kept next to it.",
        "Excel → SOLIDWORKS: {count} changed", "SOLIDWORKS → Excel: {count} updated",
        "These cells of the design table were not applied:",
        "The model and its Excel table differ in {count} places.\n\n"
        "Yes: apply the table to the model.\nNo: update the table from the model.",
        "The table was not updated: allow SOLIDWORKS 2025 to control Microsoft Excel in System Settings › Privacy & "
        "Security › Automation, or close the workbook.",
        "the model has no such parameter", "a number is expected", "S or U is expected",
        "SOLIDWORKS did not accept the value", "this parameter is not supported yet",
        "The workbook could not be read: {reason}", "Excel design table",
        "Design tables belong to parts and assemblies."),
    "russian": (
        "Таблица параметров", "Параметры",
        "Поставьте любой знак в столбце A и сохраните: параметр станет столбцом таблицы.",
        "Добавить", "Параметр", "Значение сейчас",
        "Сначала сохраните модель: её таблица параметров хранится рядом с ней как книга Excel.",
        "Excel → SOLIDWORKS: изменений {count}", "SOLIDWORKS → Excel: ячеек {count}",
        "Эти ячейки таблицы параметров не применены:",
        "Модель и её таблица Excel расходятся (мест: {count}).\n\n"
        "Да: применить таблицу к модели.\nНет: обновить таблицу по модели.",
        "Таблица не обновлена: разрешите SOLIDWORKS 2025 управлять Microsoft Excel в «Системные настройки › "
        "Конфиденциальность и безопасность › Автоматизация» или закройте книгу.",
        "в модели нет такого параметра", "здесь нужно число", "здесь нужно S или U",
        "SOLIDWORKS не принял значение", "этот параметр пока не поддерживается",
        "Не удалось прочитать книгу: {reason}", "Таблица параметров Excel",
        "Таблица параметров бывает у деталей и сборок."),
    "chinese-simplified": (
        "设计表", "参数", "在 A 列输入任意字符并保存，该参数就会成为表格的一列。", "添加", "参数", "当前值",
        "请先保存模型：设计表是保存在模型旁边的 Excel 工作簿。",
        "Excel → SOLIDWORKS：{count} 处更改", "SOLIDWORKS → Excel：{count} 个单元格", "设计表中的以下单元格未应用：",
        "模型与 Excel 表格有 {count} 处不同。\n\n是：将表格应用到模型。\n否：用模型更新表格。",
        "表格未更新：请在“系统设置 › 隐私与安全性 › 自动化”中允许 SOLIDWORKS 2025 控制 Microsoft Excel，或关闭该工作簿。",
        "模型中没有该参数", "此处需要数字", "此处需要 S 或 U", "SOLIDWORKS 未接受该值", "暂不支持该参数",
        "无法读取工作簿：{reason}", "Excel 设计表", "设计表适用于零件和装配体。"),
    "chinese": (
        "設計表格", "參數", "在 A 欄輸入任意字元並儲存，該參數就會成為表格的一欄。", "新增", "參數", "目前數值",
        "請先儲存模型：設計表格是儲存在模型旁邊的 Excel 活頁簿。",
        "Excel → SOLIDWORKS：{count} 處變更", "SOLIDWORKS → Excel：{count} 個儲存格", "設計表格中的下列儲存格未套用：",
        "模型與 Excel 表格有 {count} 處不同。\n\n是：將表格套用到模型。\n否：依模型更新表格。",
        "表格未更新：請在「系統設定 › 隱私權與安全性 › 自動化」中允許 SOLIDWORKS 2025 控制 Microsoft Excel，或關閉該活頁簿。",
        "模型中沒有此參數", "此處需要數字", "此處需要 S 或 U", "SOLIDWORKS 未接受該數值", "尚不支援此參數",
        "無法讀取活頁簿：{reason}", "Excel 設計表格", "設計表格適用於零件和組合件。"),
    "german": (
        "Tabelle", "Parameter",
        "Ein beliebiges Zeichen in Spalte A eintragen und speichern: Der Parameter wird eine Spalte der Tabelle.",
        "Hinzufügen", "Parameter", "Aktueller Wert",
        "Speichern Sie zuerst das Modell: Seine Tabelle ist eine Excel-Arbeitsmappe im selben Ordner.",
        "Excel → SOLIDWORKS, Änderungen: {count}", "SOLIDWORKS → Excel, Zellen: {count}",
        "Diese Zellen der Tabelle wurden nicht übernommen:",
        "Modell und Excel-Tabelle unterscheiden sich an {count} Stellen.\n\n"
        "Ja: Tabelle auf das Modell anwenden.\nNein: Tabelle aus dem Modell aktualisieren.",
        "Die Tabelle wurde nicht aktualisiert: Erlauben Sie SOLIDWORKS 2025 unter Systemeinstellungen › Datenschutz & "
        "Sicherheit › Automation, Microsoft Excel zu steuern, oder schließen Sie die Arbeitsmappe.",
        "Das Modell hat keinen solchen Parameter", "Hier wird eine Zahl erwartet", "Hier wird S oder U erwartet",
        "SOLIDWORKS hat den Wert nicht angenommen", "Dieser Parameter wird noch nicht unterstützt",
        "Die Arbeitsmappe ist nicht lesbar: {reason}", "Excel-Tabelle", "Tabellen gibt es für Teile und Baugruppen."),
    "french": (
        "Famille de pièces", "Paramètres",
        "Saisissez un caractère dans la colonne A et enregistrez : le paramètre devient une colonne de la table.",
        "Ajouter", "Paramètre", "Valeur actuelle",
        "Enregistrez d’abord le modèle : sa famille de pièces est un classeur Excel placé à côté de lui.",
        "Excel → SOLIDWORKS, modifications : {count}", "SOLIDWORKS → Excel, cellules : {count}",
        "Ces cellules de la famille de pièces n’ont pas été appliquées :",
        "Le modèle et sa table Excel diffèrent à {count} endroits.\n\n"
        "Oui : appliquer la table au modèle.\nNon : mettre la table à jour d’après le modèle.",
        "La table n’a pas été mise à jour : autorisez SOLIDWORKS 2025 à contrôler Microsoft Excel dans Réglages Système › "
        "Confidentialité et sécurité › Automatisation, ou fermez le classeur.",
        "le modèle n’a pas ce paramètre", "un nombre est attendu", "S ou U est attendu",
        "SOLIDWORKS n’a pas accepté la valeur", "ce paramètre n’est pas encore pris en charge",
        "Impossible de lire le classeur : {reason}", "Famille de pièces Excel",
        "Les familles de pièces concernent les pièces et les assemblages."),
    "italian": (
        "Tabella dati", "Parametri",
        "Scrivere un carattere nella colonna A e salvare: il parametro diventa una colonna della tabella.",
        "Aggiungi", "Parametro", "Valore attuale",
        "Salvare prima il modello: la sua tabella dati è una cartella di lavoro Excel accanto ad esso.",
        "Excel → SOLIDWORKS, modifiche: {count}", "SOLIDWORKS → Excel, celle: {count}",
        "Queste celle della tabella dati non sono state applicate:",
        "Il modello e la tabella Excel differiscono in {count} punti.\n\n"
        "Sì: applicare la tabella al modello.\nNo: aggiornare la tabella dal modello.",
        "La tabella non è stata aggiornata: consentire a SOLIDWORKS 2025 di controllare Microsoft Excel in Impostazioni di "
        "Sistema › Privacy e sicurezza › Automazione, oppure chiudere la cartella di lavoro.",
        "il modello non ha questo parametro", "serve un numero", "serve S oppure U",
        "SOLIDWORKS non ha accettato il valore", "parametro non ancora supportato",
        "Impossibile leggere la cartella di lavoro: {reason}", "Tabella dati Excel",
        "Le tabelle dati riguardano parti e assiemi."),
    "japanese": (
        "設計テーブル", "パラメータ", "A 列に任意の文字を入れて保存すると、そのパラメータがテーブルの列になります。",
        "追加", "パラメータ", "現在の値", "先にモデルを保存してください。設計テーブルはモデルと同じ場所の Excel ブックです。",
        "Excel → SOLIDWORKS: {count} 件の変更", "SOLIDWORKS → Excel: {count} セル", "設計テーブルの次のセルは適用されませんでした:",
        "モデルと Excel テーブルに {count} か所の違いがあります。\n\nはい: テーブルをモデルに適用します。\nいいえ: モデルからテーブルを更新します。",
        "テーブルは更新されませんでした。「システム設定 › プライバシーとセキュリティ › オートメーション」で SOLIDWORKS 2025 による "
        "Microsoft Excel の制御を許可するか、ブックを閉じてください。",
        "モデルにこのパラメータはありません", "数値が必要です", "S または U が必要です", "SOLIDWORKS が値を受け付けませんでした",
        "このパラメータにはまだ対応していません", "ブックを読み取れません: {reason}", "Excel 設計テーブル",
        "設計テーブルは部品とアセンブリで使えます。"),
    "korean": (
        "설계 테이블", "매개변수", "A 열에 아무 문자나 입력하고 저장하면 해당 매개변수가 테이블의 열이 됩니다.", "추가", "매개변수", "현재 값",
        "먼저 모델을 저장하십시오. 설계 테이블은 모델 옆에 저장되는 Excel 통합 문서입니다.",
        "Excel → SOLIDWORKS: 변경 {count}건", "SOLIDWORKS → Excel: 셀 {count}개", "설계 테이블의 다음 셀이 적용되지 않았습니다:",
        "모델과 Excel 테이블이 {count}곳에서 다릅니다.\n\n예: 테이블을 모델에 적용합니다.\n아니요: 모델로 테이블을 업데이트합니다.",
        "테이블이 업데이트되지 않았습니다. 시스템 설정 › 개인정보 보호 및 보안 › 자동화에서 SOLIDWORKS 2025가 Microsoft Excel을 "
        "제어하도록 허용하거나 통합 문서를 닫으십시오.",
        "모델에 해당 매개변수가 없습니다", "숫자가 필요합니다", "S 또는 U가 필요합니다", "SOLIDWORKS가 값을 받아들이지 않았습니다",
        "아직 지원되지 않는 매개변수입니다", "통합 문서를 읽을 수 없습니다: {reason}", "Excel 설계 테이블",
        "설계 테이블은 파트와 어셈블리에서 사용할 수 있습니다."),
    "spanish": (
        "Tabla de diseño", "Parámetros",
        "Escriba cualquier carácter en la columna A y guarde: el parámetro pasa a ser una columna de la tabla.",
        "Agregar", "Parámetro", "Valor actual",
        "Guarde primero el modelo: su tabla de diseño es un libro de Excel situado junto a él.",
        "Excel → SOLIDWORKS, cambios: {count}", "SOLIDWORKS → Excel, celdas: {count}",
        "Estas celdas de la tabla de diseño no se aplicaron:",
        "El modelo y su tabla de Excel difieren en {count} lugares.\n\n"
        "Sí: aplicar la tabla al modelo.\nNo: actualizar la tabla a partir del modelo.",
        "La tabla no se actualizó: permita que SOLIDWORKS 2025 controle Microsoft Excel en Ajustes del Sistema › Privacidad y "
        "seguridad › Automatización, o cierre el libro.",
        "el modelo no tiene ese parámetro", "se espera un número", "se espera S o U",
        "SOLIDWORKS no aceptó el valor", "este parámetro aún no es compatible",
        "No se pudo leer el libro: {reason}", "Tabla de diseño de Excel",
        "Las tablas de diseño son para piezas y ensamblajes."),
    "portuguese-brazilian": (
        "Tabela de projeto", "Parâmetros",
        "Digite qualquer caractere na coluna A e salve: o parâmetro passa a ser uma coluna da tabela.",
        "Adicionar", "Parâmetro", "Valor atual",
        "Salve o modelo primeiro: a tabela de projeto é uma pasta de trabalho do Excel ao lado dele.",
        "Excel → SOLIDWORKS, alterações: {count}", "SOLIDWORKS → Excel, células: {count}",
        "Estas células da tabela de projeto não foram aplicadas:",
        "O modelo e a tabela do Excel diferem em {count} pontos.\n\n"
        "Sim: aplicar a tabela ao modelo.\nNão: atualizar a tabela a partir do modelo.",
        "A tabela não foi atualizada: permita que o SOLIDWORKS 2025 controle o Microsoft Excel em Ajustes do Sistema › "
        "Privacidade e Segurança › Automação, ou feche a pasta de trabalho.",
        "o modelo não tem esse parâmetro", "é esperado um número", "é esperado S ou U",
        "o SOLIDWORKS não aceitou o valor", "este parâmetro ainda não é compatível",
        "Não foi possível ler a pasta de trabalho: {reason}", "Tabela de projeto do Excel",
        "Tabelas de projeto são para peças e montagens."),
    "polish": (
        "Tabela konfiguracji", "Parametry",
        "Wpisz dowolny znak w kolumnie A i zapisz: parametr stanie się kolumną tabeli.",
        "Dodaj", "Parametr", "Obecna wartość",
        "Najpierw zapisz model: jego tabela konfiguracji to skoroszyt programu Excel obok modelu.",
        "Excel → SOLIDWORKS: zmian {count}", "SOLIDWORKS → Excel: komórek {count}",
        "Te komórki tabeli konfiguracji nie zostały zastosowane:",
        "Model i jego tabela Excel różnią się w {count} miejscach.\n\n"
        "Tak: zastosuj tabelę do modelu.\nNie: zaktualizuj tabelę na podstawie modelu.",
        "Tabela nie została zaktualizowana: zezwól SOLIDWORKS 2025 na sterowanie programem Microsoft Excel w Ustawieniach "
        "systemowych › Prywatność i ochrona › Automatyzacja albo zamknij skoroszyt.",
        "model nie ma takiego parametru", "oczekiwana jest liczba", "oczekiwane jest S lub U",
        "SOLIDWORKS nie przyjął wartości", "ten parametr nie jest jeszcze obsługiwany",
        "Nie można odczytać skoroszytu: {reason}", "Tabela konfiguracji Excel",
        "Tabele konfiguracji dotyczą części i złożeń."),
    "czech": (
        "Konstrukční tabulka", "Parametry",
        "Napište libovolný znak do sloupce A a uložte: parametr se stane sloupcem tabulky.",
        "Přidat", "Parametr", "Současná hodnota",
        "Nejprve model uložte: jeho konstrukční tabulka je sešit aplikace Excel vedle něj.",
        "Excel → SOLIDWORKS: změn {count}", "SOLIDWORKS → Excel: buněk {count}",
        "Tyto buňky konstrukční tabulky nebyly použity:",
        "Model a jeho tabulka Excel se liší na {count} místech.\n\n"
        "Ano: použít tabulku na model.\nNe: aktualizovat tabulku podle modelu.",
        "Tabulka nebyla aktualizována: povolte aplikaci SOLIDWORKS 2025 ovládat Microsoft Excel v Nastavení systému › "
        "Soukromí a zabezpečení › Automatizace, nebo sešit zavřete.",
        "model takový parametr nemá", "očekává se číslo", "očekává se S nebo U",
        "SOLIDWORKS hodnotu nepřijal", "tento parametr zatím není podporován",
        "Sešit nelze přečíst: {reason}", "Konstrukční tabulka Excel", "Konstrukční tabulky patří k dílům a sestavám."),
    "turkish": (
        "Tasarım Tablosu", "Parametreler",
        "A sütununa herhangi bir karakter yazıp kaydedin: parametre tablonun bir sütunu olur.",
        "Ekle", "Parametre", "Şimdiki değer",
        "Önce modeli kaydedin: tasarım tablosu modelin yanında duran bir Excel çalışma kitabıdır.",
        "Excel → SOLIDWORKS: {count} değişiklik", "SOLIDWORKS → Excel: {count} hücre",
        "Tasarım tablosunun şu hücreleri uygulanmadı:",
        "Model ve Excel tablosu {count} yerde farklı.\n\nEvet: tabloyu modele uygula.\nHayır: tabloyu modelden güncelle.",
        "Tablo güncellenmedi: Sistem Ayarları › Gizlilik ve Güvenlik › Otomasyon bölümünde SOLIDWORKS 2025 uygulamasının "
        "Microsoft Excel’i denetlemesine izin verin ya da çalışma kitabını kapatın.",
        "modelde böyle bir parametre yok", "bir sayı bekleniyor", "S veya U bekleniyor",
        "SOLIDWORKS değeri kabul etmedi", "bu parametre henüz desteklenmiyor",
        "Çalışma kitabı okunamadı: {reason}", "Excel tasarım tablosu", "Tasarım tabloları parçalar ve montajlar içindir."),
}


def texts_for(language):
    return dict(zip(KEYS, TEXTS.get(language, TEXTS["english"]), strict=True))
