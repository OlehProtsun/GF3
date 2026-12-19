using System.ComponentModel.DataAnnotations;
using System.ComponentModel.DataAnnotations.Schema;

namespace DataAccessLayer.Models;

[Table("employee_hero_theme")]
public sealed class EmployeeHeroTheme
{
    [Key, Column("account_id")]
    public int AccountId { get; set; }

    [Required, MaxLength(7), Column("theme_id")]
    public string ThemeId { get; set; } = null!;
}
