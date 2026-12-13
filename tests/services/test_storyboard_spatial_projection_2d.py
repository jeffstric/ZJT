from services.storyboard_spatial.projection import derive_screen_projection
from services.storyboard_spatial.world_builder import (
    build_spatial_world_index,
)


def _world_index():
    return build_spatial_world_index({
        "spatial_world": {
            "space_units": [{
                "space_unit_id": "space:car",
                "coordinate_frame_2d": {
                    "x_positive": "vehicle_right",
                    "y_positive": "vehicle_front",
                },
                "points": [
                    {
                        "point_id": "point:driver",
                        "position_2d": {"x": -0.55, "y": 0.45},
                    },
                    {
                        "point_id": "point:passenger",
                        "position_2d": {"x": 0.55, "y": 0.45},
                    },
                ],
            }],
        },
    })


def test_2d_planned_points_project_from_rear_camera_without_3d_positions():
    camera = {
        "eye": {"x": 0.0, "y": -1.0, "z": 0.5},
        "target": {"x": 0.0, "y": 0.45, "z": 0.0},
        "up": {"x": 0.0, "y": 0.0, "z": 1.0},
    }

    driver = derive_screen_projection(
        {"point_id": "point:driver"}, camera, _world_index()
    )
    passenger = derive_screen_projection(
        {"point_id": "point:passenger"}, camera, _world_index()
    )

    assert driver["derived_screen_position"] == "画面左侧"
    assert passenger["derived_screen_position"] == "画面右侧"


def test_2d_projection_reverses_screen_side_when_camera_crosses_to_front():
    camera = {
        "eye": {"x": 0.0, "y": 1.2, "z": 0.5},
        "target": {"x": 0.0, "y": 0.45, "z": 0.0},
        "up": {"x": 0.0, "y": 0.0, "z": 1.0},
    }

    driver = derive_screen_projection(
        {"point_id": "point:driver"}, camera, _world_index()
    )
    passenger = derive_screen_projection(
        {"point_id": "point:passenger"}, camera, _world_index()
    )

    assert driver["derived_screen_position"] == "画面右侧"
    assert passenger["derived_screen_position"] == "画面左侧"
