"""User editable aircraft detail layouts and their native Qt editor."""
from __future__ import annotations

import json
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QInputDialog,
    QMessageBox,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
)

SETTING_KEY = "aircraftDetails/layout"
LAYOUT_VERSION = 1


def _clean_id(value):
    if not isinstance(value, str):
        return ""
    return value.strip()[:120]


def _catalog_sections(catalog):
    sections = []
    for source in catalog or []:
        if not isinstance(source, dict):
            continue
        section_id = _clean_id(source.get("id"))
        if not section_id:
            continue
        fields = []
        for field in source.get("fields", []):
            if not isinstance(field, dict):
                continue
            field_id = _clean_id(field.get("id"))
            if field_id:
                fields.append({"id": field_id, "label": str(field.get("label") or field_id)[:160]})
        sections.append({"id": section_id, "title": str(source.get("title") or section_id)[:160], "fields": fields})
    return sections


def default_layout(catalog=None):
    """Create a useful layout from the full available detail field catalog."""
    sections = {}
    for section_index, section in enumerate(_catalog_sections(catalog)):
        sections[section["id"]] = {
            "visible": True,
            "order": section_index,
            "title": section["title"],
            "fields": {
                field["id"]: {"visible": True, "order": field_index, "label": ""}
                for field_index, field in enumerate(section["fields"])
            },
        }
    return {
        "version": LAYOUT_VERSION,
        "density": "comfortable",
        "columns": "auto",
        "text_size": "standard",
        "sections": sections,
        "custom_groups": {},
    }


def normalize_layout(layout, catalog=None):
    """Validate saved settings while preserving old and newly discovered fields."""
    result = default_layout(catalog)
    source = layout if isinstance(layout, dict) else {}
    if source.get("density") in ("compact", "comfortable", "spacious"):
        result["density"] = source["density"]
    if source.get("text_size") in ("standard", "large", "extra_large"):
        result["text_size"] = source["text_size"]
    columns = source.get("columns")
    if columns == "auto" or type(columns) is int and columns in (1, 2, 3):
        result["columns"] = columns
    saved_sections = source.get("sections")
    if not isinstance(saved_sections, dict):
        saved_sections = {}

    next_section_order = max(
        (section.get("order", -1) for section in result["sections"].values()),
        default=-1,
    ) + 1
    for section_id, saved in saved_sections.items():
        section_id = _clean_id(section_id)
        if not section_id or not isinstance(saved, dict):
            continue
        section = result["sections"].setdefault(section_id, {
            "visible": True,
            "order": next_section_order,
            "title": section_id,
            "fields": {},
        })
        next_section_order += 1
        if isinstance(saved.get("visible"), bool):
            section["visible"] = saved["visible"]
        if isinstance(saved.get("order"), int):
            section["order"] = saved["order"]
        if isinstance(saved.get("title"), str):
            section["title"] = saved["title"][:160]
        saved_fields = saved.get("fields")
        if not isinstance(saved_fields, dict):
            continue
        saved_field_orders = [
            field.get("order", -1)
            for field in saved_fields.values()
            if isinstance(field, dict) and isinstance(field.get("order"), int)
        ]
        next_field_order = max(saved_field_orders, default=-1) + 1
        for field_id, field in section["fields"].items():
            if field_id not in saved_fields:
                field["order"] = next_field_order
                next_field_order += 1
        for field_id, field in saved_fields.items():
            field_id = _clean_id(field_id)
            if not field_id or not isinstance(field, dict):
                continue
            existing = section["fields"].get(field_id, {
                "visible": True,
                "order": len(section["fields"]),
                "label": "",
            })
            if isinstance(field.get("visible"), bool):
                existing["visible"] = field["visible"]
            if isinstance(field.get("order"), int):
                existing["order"] = field["order"]
            if isinstance(field.get("label"), str):
                existing["label"] = field["label"][:160]
            section["fields"][field_id] = existing
    next_section_order = max(
        (section.get("order", -1) for section in result["sections"].values()),
        default=-1,
    ) + 1
    for section_id, section in result["sections"].items():
        if section_id not in saved_sections:
            section["order"] = next_section_order
            next_section_order += 1

    saved_groups = source.get("custom_groups")
    if isinstance(saved_groups, dict):
        result["custom_groups"] = {}
        for group_id, saved in saved_groups.items():
            group_id = _clean_id(group_id)
            if not group_id or not isinstance(saved, dict):
                continue
            fields = []
            raw_fields = saved.get("fields")
            for order, field in enumerate(raw_fields if isinstance(raw_fields, list) else []):
                if not isinstance(field, dict):
                    continue
                section_id = _clean_id(field.get("section_id"))
                field_id = _clean_id(field.get("field_id"))
                if not section_id or not field_id:
                    continue
                fields.append({
                    "section_id": section_id,
                    "field_id": field_id,
                    "visible": field.get("visible") if isinstance(field.get("visible"), bool) else True,
                    "order": field.get("order") if isinstance(field.get("order"), int) else order,
                    "label": field.get("label", "")[:160] if isinstance(field.get("label", ""), str) else "",
                })
            title = saved.get("title")
            result["custom_groups"][group_id] = {
                "title": title[:160] if isinstance(title, str) else group_id,
                "visible": saved.get("visible") if isinstance(saved.get("visible"), bool) else True,
                "order": saved.get("order") if isinstance(saved.get("order"), int) else len(result["custom_groups"]),
                "fields": fields,
            }
    return result


def load_layout(settings=None, catalog=None):
    """Load from the UI settings store provided by the desktop shell."""
    if settings is None:
        return default_layout(catalog)
    raw = settings.value(SETTING_KEY, "")
    try:
        saved = json.loads(raw) if isinstance(raw, str) and raw else raw
    except (TypeError, ValueError):
        saved = None
    return normalize_layout(saved, catalog)


def save_layout(layout, settings=None):
    """Write normalized layout JSON to the desktop's existing UI settings store."""
    normalized = normalize_layout(layout)
    if settings is not None:
        settings.setValue(SETTING_KEY, json.dumps(
            normalized, ensure_ascii=False, separators=(",", ":"),
        ))
        if hasattr(settings, "sync"):
            settings.sync()
    return normalized


class AircraftDetailLayoutDialog(QDialog):
    """Keyboard accessible editor for section and field presentation."""

    def __init__(self, catalog, layout, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Customise aircraft details")
        self.setAccessibleName("Customise aircraft detail layout")
        self.setMinimumSize(560, 430)
        self.resize(720, 600)
        self._catalog = _catalog_sections(catalog)
        self._draft = normalize_layout(layout, catalog)
        self._build()
        self._populate(normalize_layout(layout, catalog))

    def _build(self):
        outer = QVBoxLayout(self)
        intro = QLabel("Choose what appears, rename headings and fields, and arrange their order.")
        intro.setWordWrap(True)
        outer.addWidget(intro)

        options = QHBoxLayout()
        options.addWidget(QLabel("Density"))
        self.density = QComboBox()
        self.density.setAccessibleName("Detail layout density")
        for key, label in (("compact", "Compact"), ("comfortable", "Comfortable"), ("spacious", "Spacious")):
            self.density.addItem(label, key)
        options.addWidget(self.density)
        options.addWidget(QLabel("Columns"))
        self.columns = QComboBox()
        self.columns.setAccessibleName("Detail layout columns")
        self.columns.addItem("Auto", "auto")
        for count in (1, 2, 3):
            self.columns.addItem(str(count), count)
        options.addWidget(self.columns)
        options.addWidget(QLabel("Text size"))
        self.text_size = QComboBox()
        self.text_size.setAccessibleName("Aircraft detail text size")
        for key, label in (("standard", "Standard"), ("large", "Large"), ("extra_large", "Extra large")):
            self.text_size.addItem(label, key)
        options.addWidget(self.text_size)
        options.addStretch(1)
        outer.addLayout(options)

        self.tree = QTreeWidget()
        self.tree.setAccessibleName("Aircraft detail sections and fields")
        self.tree.setHeaderLabels(["Show", "Section or field", "Custom label"])
        self.tree.setColumnWidth(0, 65)
        self.tree.setColumnWidth(1, 255)
        self.tree.setAlternatingRowColors(True)
        self.tree.setRootIsDecorated(True)
        self.tree.setUniformRowHeights(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        outer.addWidget(self.tree, 1)

        group_actions = QHBoxLayout()
        self.add_group = QPushButton("Add custom group")
        self.add_group.clicked.connect(self._add_custom_group)
        self.add_field = QPushButton("Add selected field to group…")
        self.add_field.clicked.connect(self._add_field_to_group)
        self.remove_item = QPushButton("Remove group or field")
        self.remove_item.clicked.connect(self._remove_custom_item)
        group_actions.addWidget(self.add_group)
        group_actions.addWidget(self.add_field)
        group_actions.addWidget(self.remove_item)
        outer.addLayout(group_actions)

        actions = QHBoxLayout()
        self.move_up = QPushButton("Move up")
        self.move_up.clicked.connect(lambda: self._move(-1))
        self.move_down = QPushButton("Move down")
        self.move_down.clicked.connect(lambda: self._move(1))
        self.reset = QPushButton("Reset layout")
        self.reset.clicked.connect(self._reset)
        actions.addWidget(self.move_up)
        actions.addWidget(self.move_down)
        actions.addWidget(self.reset)
        outer.addLayout(actions)

        self.button_box = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            parent=self,
        )
        self.button_box.button(QDialogButtonBox.StandardButton.Ok).setText("Apply layout")
        self.button_box.accepted.connect(self.accept)
        self.button_box.rejected.connect(self.reject)
        outer.addWidget(self.button_box)

    @staticmethod
    def _set_editable(item, column, enabled):
        flags = item.flags()
        if enabled:
            flags |= Qt.ItemFlag.ItemIsEditable
        else:
            flags &= ~Qt.ItemFlag.ItemIsEditable
        item.setFlags(flags)

    def _populate(self, layout):
        self.tree.clear()
        self._draft = normalize_layout(layout, self._catalog)
        density_index = self.density.findData(layout.get("density", "comfortable"))
        self.density.setCurrentIndex(max(0, density_index))
        column_index = self.columns.findData(layout.get("columns", 1))
        self.columns.setCurrentIndex(max(0, column_index))
        text_size_index = self.text_size.findData(layout.get("text_size", "standard"))
        self.text_size.setCurrentIndex(max(0, text_size_index))
        sections = layout.get("sections", {})
        groups = layout.get("custom_groups", {})
        ordered = [
            (section.get("order", 0), 0, section_id, "section", section)
            for section_id, section in sections.items()
        ] + [
            (group.get("order", 0), 1, group_id, "custom_group", group)
            for group_id, group in groups.items()
        ]
        for _, _, item_id, kind, config in sorted(ordered, key=lambda entry: (entry[0], entry[1], entry[2])):
            if kind == "custom_group":
                self._add_group_item(item_id, config)
                continue
            section_id = item_id
            section = config
            item = QTreeWidgetItem(["", section.get("title", section_id), ""])
            item.setData(0, Qt.ItemDataRole.UserRole, ("section", section_id))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(0, Qt.CheckState.Checked if section.get("visible", True) else Qt.CheckState.Unchecked)
            item.setToolTip(1, "Section heading. Rename or reorder this group.")
            self._set_editable(item, 1, True)
            self._set_editable(item, 2, False)
            self.tree.addTopLevelItem(item)
            fields = section.get("fields", {})
            for field_id, field in sorted(fields.items(), key=lambda pair: (pair[1].get("order", 0), pair[0])):
                label = self._field_source_label(section_id, field_id)
                child = QTreeWidgetItem(["", label, field.get("label", "")])
                child.setData(0, Qt.ItemDataRole.UserRole, ("field", section_id, field_id))
                child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                child.setCheckState(0, Qt.CheckState.Checked if field.get("visible", True) else Qt.CheckState.Unchecked)
                child.setToolTip(1, "Detail field. Select it and use Move up or Move down.")
                child.setToolTip(2, "Optional label override. Clear it to use the standard field name.")
                self._set_editable(child, 1, False)
                self._set_editable(child, 2, True)
                item.addChild(child)
            item.setExpanded(True)

    def _add_group_item(self, group_id, group):
        item = QTreeWidgetItem(["", group.get("title", "Custom group"), ""])
        item.setData(0, Qt.ItemDataRole.UserRole, ("custom_group", group_id))
        item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(0, Qt.CheckState.Checked if group.get("visible", True) else Qt.CheckState.Unchecked)
        item.setToolTip(1, "Custom group. Rename this group or reorder it with the arrow buttons.")
        self._set_editable(item, 1, True)
        self._set_editable(item, 2, False)
        self.tree.addTopLevelItem(item)
        fields = sorted(group.get("fields", []), key=lambda field: (field.get("order", 0), field.get("section_id", ""), field.get("field_id", "")))
        for field in fields:
            section_id = field["section_id"]
            field_id = field["field_id"]
            source_label = self._field_source_label(section_id, field_id)
            text = f"{source_label} · {section_id}"
            child = QTreeWidgetItem(["", text, field.get("label", "")])
            child.setData(0, Qt.ItemDataRole.UserRole, ("custom_field", group_id, section_id, field_id))
            child.setFlags(child.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            child.setCheckState(0, Qt.CheckState.Checked if field.get("visible", True) else Qt.CheckState.Unchecked)
            child.setToolTip(1, f"Original field {section_id} / {field_id}; its source section remains separately available.")
            child.setToolTip(2, "Optional custom label for this group. Clear it to use the original field name.")
            self._set_editable(child, 1, False)
            self._set_editable(child, 2, True)
            item.addChild(child)
        item.setExpanded(True)

    def _add_custom_group(self):
        title, accepted = QInputDialog.getText(self, "Add custom group", "Group name")
        title = title.strip()
        if not accepted or not title:
            return
        self._draft = self.layout_config()
        groups = self._draft.setdefault("custom_groups", {})
        group_id = "custom-" + uuid.uuid4().hex[:16]
        while group_id in groups:
            group_id = "custom-" + uuid.uuid4().hex[:16]
        section_orders = [section.get("order", 0) for section in self._draft["sections"].values()]
        group_orders = [group.get("order", 0) for group in groups.values()]
        groups[group_id] = {
            "title": title[:160], "visible": True,
            "order": max(section_orders + group_orders, default=-1) + 1,
            "fields": [],
        }
        self._populate(self._draft)

    def _add_field_to_group(self):
        selected = self.tree.currentItem()
        role = selected.data(0, Qt.ItemDataRole.UserRole) if selected else None
        self._draft = self.layout_config()
        groups = self._draft.get("custom_groups", {})
        target_group_id = None
        if role and role[0] == "field":
            section_id, field_id = role[1], role[2]
        elif role and role[0] == "custom_field":
            section_id, field_id = role[2], role[3]
            target_group_id = role[1]
        elif role and role[0] == "custom_group":
            target_group_id = role[1]
            choices = []
            references = []
            for section in self._catalog:
                for field in section["fields"]:
                    choices.append(f"{section['title']} · {field['label']} ({section['id']}.{field['id']})")
                    references.append((section["id"], field["id"]))
            if not choices:
                QMessageBox.information(self, "No fields available", "There are no source fields to add.")
                return
            choice, accepted = QInputDialog.getItem(self, "Add field to group", "Aircraft detail field", choices, 0, False)
            if not accepted:
                return
            section_id, field_id = references[choices.index(choice)]
        else:
            QMessageBox.information(self, "Choose a field", "Select a source field or custom group first.")
            return
        if not groups:
            QMessageBox.information(self, "Add a group first", "Create a custom group before adding fields.")
            return
        if target_group_id is not None:
            group_id = target_group_id
        else:
            choices = [f"{group['title']} ({group_id})" for group_id, group in sorted(groups.items(), key=lambda pair: (pair[1].get("order", 0), pair[0]))]
            selected_title, accepted = QInputDialog.getItem(self, "Add field to group", "Custom group", choices, 0, False)
            if not accepted:
                return
            group_id = next(key for key, group in groups.items() if selected_title == f"{group['title']} ({key})")
        group = groups[group_id]
        if any(field["section_id"] == section_id and field["field_id"] == field_id for field in group["fields"]):
            return
        group["fields"].append({
            "section_id": section_id, "field_id": field_id,
            "visible": True, "order": len(group["fields"]), "label": "",
        })
        self._populate(self._draft)

    def _remove_custom_item(self):
        selected = self.tree.currentItem()
        role = selected.data(0, Qt.ItemDataRole.UserRole) if selected else None
        self._draft = self.layout_config()
        groups = self._draft.get("custom_groups", {})
        if role and role[0] == "custom_group":
            groups.pop(role[1], None)
        elif role and role[0] == "custom_field":
            group = groups.get(role[1])
            if group is not None:
                group["fields"] = [
                    field for field in group["fields"]
                    if (field["section_id"], field["field_id"]) != (role[2], role[3])
                ]
        else:
            QMessageBox.information(self, "Choose a custom group", "Select a custom group or a field inside one.")
            return
        self._populate(self._draft)

    def _field_source_label(self, section_id, field_id):
        for section in self._catalog:
            if section["id"] == section_id:
                for field in section["fields"]:
                    if field["id"] == field_id:
                        return field["label"]
        return field_id

    def _move(self, direction):
        item = self.tree.currentItem()
        if item is None:
            return
        parent = item.parent()
        index = parent.indexOfChild(item) if parent else self.tree.indexOfTopLevelItem(item)
        count = parent.childCount() if parent else self.tree.topLevelItemCount()
        target = max(0, min(count - 1, index + direction))
        if target == index:
            return
        if parent:
            parent.removeChild(item)
            parent.insertChild(target, item)
        else:
            self.tree.takeTopLevelItem(index)
            self.tree.insertTopLevelItem(target, item)
        self.tree.setCurrentItem(item)
        self.tree.setFocus()

    def _reset(self):
        self._populate(default_layout(self._catalog))

    def layout_config(self):
        """Return the draft; callers persist it only after the dialog is accepted."""
        sections = {}
        custom_groups = {}
        for section_index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(section_index)
            if item is None:
                continue
            role = item.data(0, Qt.ItemDataRole.UserRole)
            if not role:
                continue
            item_kind = role[0]
            fields = {}
            custom_fields = []
            for field_index in range(item.childCount()):
                child = item.child(field_index)
                if child is None:
                    continue
                field_role = child.data(0, Qt.ItemDataRole.UserRole)
                if not field_role:
                    continue
                if field_role[0] == "field":
                    fields[field_role[2]] = {
                        "visible": child.checkState(0) == Qt.CheckState.Checked,
                        "order": field_index,
                        "label": child.text(2).strip(),
                    }
                elif field_role[0] == "custom_field":
                    custom_fields.append({
                        "section_id": field_role[2],
                        "field_id": field_role[3],
                        "visible": child.checkState(0) == Qt.CheckState.Checked,
                        "order": field_index,
                        "label": child.text(2).strip(),
                    })
            if item_kind == "section":
                section_id = role[1]
                sections[section_id] = {
                    "visible": item.checkState(0) == Qt.CheckState.Checked,
                    "order": section_index,
                    "title": item.text(1).strip() or section_id,
                    "fields": fields,
                }
            elif item_kind == "custom_group":
                group_id = role[1]
                custom_groups[group_id] = {
                    "visible": item.checkState(0) == Qt.CheckState.Checked,
                    "order": section_index,
                    "title": item.text(1).strip() or "Custom group",
                    "fields": custom_fields,
                }
        return normalize_layout({
            "version": LAYOUT_VERSION,
            "density": self.density.currentData(),
            "columns": self.columns.currentData(),
            "text_size": self.text_size.currentData(),
            "sections": sections,
            "custom_groups": custom_groups,
        }, self._catalog)
