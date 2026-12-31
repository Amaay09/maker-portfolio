from .schemas import DesignSpec, Feature, Parameter


def mounting_plate(name: str = "Mounting plate") -> DesignSpec:
    p = {
        "width": Parameter(value=100, label="Width", min=20, max=500),
        "depth": Parameter(value=70, label="Depth", min=20, max=500),
        "thickness": Parameter(value=6, label="Thickness", min=2, max=40),
        "hole_diameter": Parameter(value=5, label="Hole diameter", min=1, max=30),
        "edge_offset": Parameter(value=10, label="Hole edge offset", min=4, max=100),
    }
    return DesignSpec(name=name, purpose="A rectangular mounting plate with four holes", parameters=p, features=[
        Feature(id="plate", operation="box", params={"width": "$width", "depth": "$depth", "height": "$thickness", "centered": 1}),
        Feature(id="holes", operation="circular_pattern", inputs=["plate"], params={"cut": "hole", "diameter": "$hole_diameter", "positions": [["-$width/2+$edge_offset", "-$depth/2+$edge_offset"], ["$width/2-$edge_offset", "-$depth/2+$edge_offset"], ["$width/2-$edge_offset", "$depth/2-$edge_offset"], ["-$width/2+$edge_offset", "$depth/2-$edge_offset"]]}),
    ], result_feature="holes", assumptions=["Four symmetric through-holes", "Origin is at the plate centre"])


def template_catalog() -> dict[str, str]:
    return {
        "mounting_plate": "Rectangular plate with four holes",
        "spacer": "Cylindrical spacer or bushing",
        "enclosure": "Open-top electronics enclosure",
        "l_bracket": "Right-angle mounting bracket",
        "phone_stand": "Angled phone support with front lip",
        "clamp": "Simple C-shaped fixture clamp",
    }


def spacer() -> DesignSpec:
    return DesignSpec(name="Spacer bushing", purpose="Cylindrical distance spacer", parameters={
        "outer_diameter": Parameter(value=18, label="Outer diameter", min=3, max=200),
        "inner_diameter": Parameter(value=6, label="Inner diameter", min=1, max=100),
        "height": Parameter(value=12, label="Height", min=1, max=200),
    }, features=[
        Feature(id="outer", operation="cylinder", params={"radius": "$outer_diameter/2", "height": "$height"}),
        Feature(id="inner", operation="cylinder", params={"radius": "$inner_diameter/2", "height": "$height"}),
        Feature(id="body", operation="subtract", inputs=["outer", "inner"]),
    ], result_feature="body", assumptions=["Concentric through bore"])


def l_bracket() -> DesignSpec:
    return DesignSpec(name="L bracket", purpose="Right-angle support bracket", parameters={
        "width": Parameter(value=50, label="Width", min=10, max=300),
        "leg_depth": Parameter(value=40, label="Base depth", min=10, max=300),
        "leg_height": Parameter(value=50, label="Upright height", min=10, max=300),
        "thickness": Parameter(value=5, label="Thickness", min=2, max=30),
    }, features=[
        Feature(id="base", operation="box", params={"width": "$width", "depth": "$leg_depth", "height": "$thickness", "centered": 1}),
        Feature(id="wall", operation="box", params={"width": "$width", "depth": "$thickness", "height": "$leg_height", "centered": 1}),
        Feature(id="wall_pos", operation="translate", inputs=["wall"], params={"vector": [0, "-$leg_depth/2+$thickness/2", "$leg_height/2-$thickness/2"]}),
        Feature(id="body", operation="union", inputs=["base", "wall_pos"]),
    ], result_feature="body", assumptions=["Solid 90-degree bracket", "Mounting holes can be added by revision"])


def enclosure() -> DesignSpec:
    return DesignSpec(name="Electronics enclosure", purpose="Open-top protective box", parameters={
        "width": Parameter(value=100, label="Outer width", min=5, max=500),
        "depth": Parameter(value=70, label="Outer depth", min=5, max=500),
        "height": Parameter(value=35, label="Outer height", min=3, max=300),
        "wall": Parameter(value=3, label="Wall thickness", min=0.5, max=15),
    }, features=[
        Feature(id="outer", operation="box", params={"width": "$width", "depth": "$depth", "height": "$height", "centered": 1}),
        Feature(id="cavity", operation="box", params={"width": "$width-2*$wall", "depth": "$depth-2*$wall", "height": "$height", "centered": 1}),
        Feature(id="cavity_up", operation="translate", inputs=["cavity"], params={"vector": [0, 0, "$wall"]}),
        Feature(id="body", operation="subtract", inputs=["outer", "cavity_up"]),
    ], result_feature="body", assumptions=["Open top", "Uniform walls and base"])


def phone_stand() -> DesignSpec:
    return DesignSpec(name="Phone stand", purpose="Desktop phone support", parameters={
        "width": Parameter(value=75, label="Width", min=45, max=150),
        "base_depth": Parameter(value=90, label="Base depth", min=50, max=180),
        "back_height": Parameter(value=120, label="Back height", min=70, max=220),
        "thickness": Parameter(value=6, label="Thickness", min=3, max=15),
        "angle": Parameter(value=20, label="Back tilt", min=5, max=40, unit="deg"),
        "lip_height": Parameter(value=14, label="Lip height", min=5, max=30),
    }, features=[
        Feature(id="base", operation="box", params={"width": "$width", "depth": "$base_depth", "height": "$thickness", "centered": 1}),
        Feature(id="back", operation="box", params={"width": "$width", "depth": "$thickness", "height": "$back_height", "centered": 1}),
        Feature(id="back_tilt", operation="rotate", inputs=["back"], params={"axis_start": [0,0,0], "axis_end": [1,0,0], "angle": "-$angle"}),
        Feature(id="back_pos", operation="translate", inputs=["back_tilt"], params={"vector": [0, "$base_depth/2-$thickness*2", "$back_height/2"]}),
        Feature(id="lip", operation="box", params={"width": "$width", "depth": "$thickness", "height": "$lip_height", "centered": 1}),
        Feature(id="lip_pos", operation="translate", inputs=["lip"], params={"vector": [0, "-$base_depth/2+$thickness", "$lip_height/2"]}),
        Feature(id="body", operation="union", inputs=["base", "back_pos", "lip_pos"]),
    ], result_feature="body", assumptions=["Portrait orientation", "Desktop use"])


def clamp() -> DesignSpec:
    return DesignSpec(name="C clamp body", purpose="Simple fixture clamp frame", parameters={
        "width": Parameter(value=25, label="Body width", min=10, max=100),
        "opening": Parameter(value=45, label="Jaw opening", min=10, max=150),
        "reach": Parameter(value=55, label="Throat reach", min=20, max=200),
        "thickness": Parameter(value=10, label="Frame thickness", min=4, max=30),
    }, features=[
        Feature(id="spine", operation="box", params={"width": "$width", "depth": "$thickness", "height": "$opening+2*$thickness", "centered": 1}),
        Feature(id="top", operation="box", params={"width": "$width", "depth": "$reach", "height": "$thickness", "centered": 1}),
        Feature(id="top_pos", operation="translate", inputs=["top"], params={"vector": [0, "$reach/2-$thickness/2", "$opening/2+$thickness/2"]}),
        Feature(id="bottom", operation="box", params={"width": "$width", "depth": "$reach", "height": "$thickness", "centered": 1}),
        Feature(id="bottom_pos", operation="translate", inputs=["bottom"], params={"vector": [0, "$reach/2-$thickness/2", "-$opening/2-$thickness/2"]}),
        Feature(id="body", operation="union", inputs=["spine", "top_pos", "bottom_pos"]),
    ], result_feature="body", assumptions=["Frame only; screw mechanism excluded"])


TEMPLATES = {"mounting_plate": mounting_plate, "spacer": spacer, "enclosure": enclosure, "l_bracket": l_bracket, "phone_stand": phone_stand, "clamp": clamp}
